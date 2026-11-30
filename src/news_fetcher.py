"""实时新闻抓取、低质过滤、正文深抓、去重与本地归档模块。

核心能力：
1. 并发抓取国内要闻 / 国际风云 / 科技与AI前沿三大板块 RSS 源并过滤 7 天前旧源
2. 自动剔除电商导购、食谱、抽奖、纯图集等与车载新闻无关的噪音条目
3. 对 RSS 摘要过短（如仅有电头）的头条自动并发抓取原网页正文段落，确保零成本模式下也能产出详实 15 分钟播音稿
4. 按日期归档至 data/archive/YYYY-MM-DD.json，供日更 15 分钟 / 周评 1 小时 / 热点专题共用
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import html
import json
from pathlib import Path
import re
import time
from typing import Any

from bs4 import BeautifulSoup
import feedparser
import httpx


NOISE_KEYWORDS = (
    "直达链接", "到手价", "首发价", "天猫", "京东", "拼多多", "优惠券", "黑五",
    "食谱", "菜谱", "抽奖", "会员文章", "本周看什么", "本月玩什么", "值得买",
    "图集", "高清图", "组图", "视频丨", "微视频", "海报丨", "一图看懂",
    "鼠标开售", "键盘", "电竞鼠", "买什么", "折扣", "促销",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


@dataclass
class NewsItem:
    title: str
    summary: str
    source: str
    category: str
    category_label: str
    published: str
    link: str
    body_paragraphs: list[str] = field(default_factory=list)


def clean_html_text(raw: str, is_title: bool = False) -> str:
    """清理新闻文本中的 HTML 标签、网址、通讯社电头与编辑尾巴（绝不误伤正文首字）。"""
    if not raw:
        return ""
    text = html.unescape(raw)
    soup = BeautifulSoup(text, "html.parser")
    text = soup.get_text(" ", strip=True)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"#\d+;", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not is_title:
        # 仅在明确出现通讯社电头或“X月X日电/消息”时才裁切电头，绝不误伤正常首字
        text = re.sub(
            r"^(?:新华社|中新社|中新网|央视网消息|央视新闻客户端消息|央视新闻|人民网|澎湃新闻|IT之家|36氪)"
            r"(?:[\u4e00-\u9fa5]{0,8})?"
            r"(?:\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*(?:电|消息))?"
            r"(?:\s*[（(][^）)]{1,24}[）)])?\s*[,，:：]?\s*",
            "",
            text,
        )
        text = re.sub(
            r"^(?:[\u4e00-\u9fa5]{2,5}\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日\s*(?:电|消息)\s*(?:[（(][^）)]{1,24}[）)])?\s*[,，:：]?\s*",
            "",
            text,
        )
        # 清理句首孤立标点
        text = re.sub(r"^[,，、:：;；\s]+", "", text)

    text = re.sub(r"（完）|\(完\)|【编辑[:：][^】]+】|责任编辑[:：].*$|原标题[:：]\s*", "", text)
    text = re.sub(r"（记者[^）]{1,30}）|\(记者[^)]{1,30}\)|（[^）]{1,12}摄）", "", text)
    text = re.sub(r"查看全文.*$|下载少数派客户端.*$|Matrix首页推荐.*$|相关阅读[:：].*$", "", text)
    text = re.sub(r"([:：;；])\s*。", "。", text)
    return text.strip()


def _is_noise_item(title: str, summary: str) -> bool:
    blob = f"{title} {summary}"
    if any(k in blob for k in NOISE_KEYWORDS):
        return True
    if len(title) < 8:
        return True
    return False


def _is_similar(a: str, b: str, threshold: float = 0.65) -> bool:
    if not a or not b:
        return False
    return SequenceMatcher(None, a, b).ratio() >= threshold


def _extract_article_paragraphs(html_bytes: bytes) -> list[str]:
    """从新闻网页 HTML 中提取干净的正文段落列表。"""
    soup = BeautifulSoup(html_bytes, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]):
        tag.decompose()

    # 优先匹配常见中文新闻正文容器
    selectors = [
        "div.left_zw",
        "div.content_desc",
        "article",
        "div.post_content",
        "div#paragraph",
        "div.article-content",
        "main",
    ]
    container = None
    for sel in selectors:
        found = soup.select_one(sel)
        if found and len(found.get_text(strip=True)) >= 120:
            container = found
            break
    if container is None:
        container = soup.body or soup

    paragraphs: list[str] = []
    seen: set[str] = set()
    for p in container.find_all("p"):
        # 如果该段落主要是超链接（推荐阅读/侧边栏导航），直接跳过
        full_raw = p.get_text(" ", strip=True)
        link_text_len = sum(len(a.get_text(strip=True)) for a in p.find_all("a"))
        if full_raw and link_text_len / max(1, len(full_raw)) > 0.55:
            continue
        txt = clean_html_text(full_raw, is_title=False)
        if len(txt) < 28:
            continue
        # 跳过法条编码/海关编号类冷冰冰表格条目
        if re.match(r"^[0-9][A-Z][0-9]{2,}|^[a-z]\.", txt):
            continue
        if any(bad in txt for bad in ("版权声明", "扫码", "关注微信", "免责声明", "广告", "点击进入", "客户端", "ICP备", "新华社发", "完整名单可查看")):
            continue
        if txt in seen:
            continue
        seen.add(txt)
        paragraphs.append(txt)
        if sum(len(x) for x in paragraphs) >= 720 or len(paragraphs) >= 4:
            break
    return paragraphs


async def _fetch_single_feed(
    client: httpx.AsyncClient,
    category: str,
    category_label: str,
    source_name: str,
    url: str,
) -> tuple[str, list[NewsItem], str | None]:
    try:
        resp = await client.get(url, headers=HEADERS, follow_redirects=True)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        items: list[NewsItem] = []
        cutoff_ts = time.time() - 7 * 86400
        for entry in parsed.entries[:20]:
            pub_struct = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
            if pub_struct:
                try:
                    entry_ts = datetime(*pub_struct[:6], tzinfo=timezone.utc).timestamp()
                    if entry_ts < cutoff_ts:
                        continue
                except Exception:
                    pass
            title = clean_html_text(getattr(entry, "title", ""), is_title=True)
            summary = clean_html_text(
                getattr(entry, "summary", "") or getattr(entry, "description", ""),
                is_title=False,
            )
            if _is_noise_item(title, summary):
                continue
            published = getattr(entry, "published", "") or getattr(entry, "updated", "")
            link = getattr(entry, "link", "")
            items.append(
                NewsItem(
                    title=title,
                    summary=summary[:460],
                    source=source_name,
                    category=category,
                    category_label=category_label,
                    published=published,
                    link=link,
                )
            )
        return source_name, items, None
    except Exception as exc:
        return source_name, [], f"{type(exc).__name__}: {exc}"


async def _enrich_articles(
    grouped: dict[str, list[NewsItem]],
    max_per_category: int = 8,
    timeout_s: float = 8.0,
) -> int:
    """对头条候选新闻自动并发补抓正文，避免 RSS 摘要过短导致播报空洞。"""
    targets: list[NewsItem] = []
    for items in grouped.values():
        for it in items[:max_per_category]:
            if it.link and (len(it.summary) < 220 or _is_similar(it.title, it.summary, 0.75)):
                targets.append(it)

    if not targets:
        return 0

    sem = asyncio.Semaphore(6)
    enriched = 0

    async def _fetch_one(client: httpx.AsyncClient, item: NewsItem) -> None:
        nonlocal enriched
        async with sem:
            try:
                r = await client.get(item.link, headers=HEADERS, follow_redirects=True)
                if r.status_code != 200:
                    return
                paras = _extract_article_paragraphs(r.content)
                if paras:
                    item.body_paragraphs = paras
                    if len(item.summary) < 120:
                        item.summary = " ".join(paras[:2])[:420]
                    enriched += 1
            except Exception:
                return

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        await asyncio.gather(*(_fetch_one(client, it) for it in targets))
    return enriched


async def fetch_all_news(
    feeds_config: dict[str, Any],
    timeout_s: float = 12.0,
    enrich_full_text: bool = True,
) -> tuple[dict[str, list[NewsItem]], list[str]]:
    """并发抓取全部板块新闻源、跨板块去重，并补抓头条正文。"""
    tasks = []
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        for category, cat_cfg in feeds_config.items():
            label = cat_cfg.get("label", category)
            for src in cat_cfg.get("sources", []):
                tasks.append(
                    _fetch_single_feed(
                        client,
                        category=category,
                        category_label=label,
                        source_name=src["name"],
                        url=src["url"],
                    )
                )
        results = await asyncio.gather(*tasks)

    grouped: dict[str, list[NewsItem]] = {cat: [] for cat in feeds_config}
    all_seen_titles: list[str] = []
    logs: list[str] = []

    for source_name, items, err in results:
        if err:
            logs.append(f"[WARN] {source_name} 抓取失败: {err}")
            continue
        logs.append(f"[OK]   {source_name}: 筛选有效 {len(items)} 条")
        for item in items:
            if any(_is_similar(item.title, seen) for seen in all_seen_titles):
                continue
            all_seen_titles.append(item.title)
            grouped.setdefault(item.category, []).append(item)

    if enrich_full_text:
        cnt = await _enrich_articles(grouped, max_per_category=8)
        logs.append(f"[OK]   头条正文深抓补全: {cnt} 篇")

    return grouped, logs


def save_archive(
    grouped_news: dict[str, list[NewsItem]],
    archive_dir: Path,
    date_str: str | None = None,
) -> Path:
    """将当日抓取的新闻归档保存，供周汇总与专题报道复用。"""
    archive_dir.mkdir(parents=True, exist_ok=True)
    date_str = date_str or datetime.now().strftime("%Y-%m-%d")
    out_path = archive_dir / f"{date_str}.json"
    payload = {
        "date": date_str,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "categories": {
            cat: [asdict(item) for item in items]
            for cat, items in grouped_news.items()
        },
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def load_recent_archives(archive_dir: Path, days: int = 7) -> dict[str, list[dict[str, Any]]]:
    """读取最近 N 天归档新闻，用于每周 1 小时深度汇总分析与热点专题筛选。"""
    merged: dict[str, list[dict[str, Any]]] = {}
    if not archive_dir.exists():
        return merged

    today = datetime.now().date()
    seen_titles: list[str] = []
    for offset in range(days):
        d = (today - timedelta(days=offset)).strftime("%Y-%m-%d")
        f = archive_dir / f"{d}.json"
        if not f.exists():
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        for cat, items in data.get("categories", {}).items():
            bucket = merged.setdefault(cat, [])
            for item in items:
                title = item.get("title", "")
                if any(_is_similar(title, s, 0.72) for s in seen_titles):
                    continue
                seen_titles.append(title)
                item_copy = dict(item)
                item_copy["archive_date"] = d
                bucket.append(item_copy)
    return merged
