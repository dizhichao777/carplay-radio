"""广播新闻稿编排与 AI 主编撰写模块（全面支持日更 15 分钟 / 周评 1 小时 / 热点专题三体裁）。

支持三种模式：
1. 零成本自动编排模式（免费无 API Key 也能完整运行 daily / weekly / special 三种节目）
2. AI 主编模式（可选接入 DeepSeek / 智谱 / 通义千问 / Gemini / OpenAI 等任意兼容 API，每周 1 小时自动分章撰稿）
3. 精编 JSON 脚本模式（直接渲染指定脚本文件）
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import datetime
import json
import os
from pathlib import Path
import re
from typing import Any

import httpx

from .news_fetcher import NewsItem


@dataclass
class BroadcastItem:
    """单条广播新闻或专题小节。"""
    chapter_title: str
    paragraphs: list[str]
    source_note: str = ""


@dataclass
class BroadcastSection:
    """新闻板块（如：国内要闻 / 国际风云 / 科技与AI前沿）。"""
    key: str
    title: str
    intro_line: str
    items: list[BroadcastItem] = field(default_factory=list)


@dataclass
class ShowScript:
    """完整一期电台播音稿结构。"""
    episode_id: str
    show_type: str  # daily | weekly | special
    title: str
    date_str: str
    description: str
    opening_greeting: str
    headlines_preview: list[str]
    sections: list[BroadcastSection]
    closing_signoff: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> "ShowScript":
        raw = json.loads(path.read_text(encoding="utf-8"))
        sections = [
            BroadcastSection(
                key=s["key"],
                title=s["title"],
                intro_line=s.get("intro_line", ""),
                items=[
                    BroadcastItem(
                        chapter_title=it["chapter_title"],
                        paragraphs=it["paragraphs"],
                        source_note=it.get("source_note", ""),
                    )
                    for it in s.get("items", [])
                ],
            )
            for s in raw.get("sections", [])
        ]
        return cls(
            episode_id=raw["episode_id"],
            show_type=raw.get("show_type", "daily"),
            title=raw["title"],
            date_str=raw["date_str"],
            description=raw.get("description", ""),
            opening_greeting=raw["opening_greeting"],
            headlines_preview=raw.get("headlines_preview", []),
            sections=sections,
            closing_signoff=raw["closing_signoff"],
        )

    def char_count(self) -> int:
        total = len(self.opening_greeting) + len(self.closing_signoff)
        total += sum(len(h) for h in self.headlines_preview)
        for sec in self.sections:
            total += len(sec.intro_line)
            for it in sec.items:
                total += sum(len(p) for p in it.paragraphs)
        return total


def _weekday_cn(date_str: str) -> str:
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    names = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    return names[dt.weekday()]


def _season_tip(month: int) -> str:
    if month in (11, 12, 1, 2):
        return "最近早晚天凉，上车出发前记得让车子热一热、暖风开舒服了再走。"
    if month in (6, 7, 8):
        return "天气偏热，行车注意防晒补水，也别把空调温度调得太低。"
    return "路上车流不少，保持好安全车距，系好安全带，咱们稳稳出发。"


def _split_spoken_paragraphs(text: str, max_chunk_chars: int = 155) -> list[str]:
    """按中文句末标点将较长正文切分为适合女主播自然换气的播音段落。"""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    sentences = re.split(r"(?<=[。！？])", cleaned)
    chunks: list[str] = []
    buf = ""
    for sent in sentences:
        s = sent.strip()
        if not s:
            continue
        if len(buf) + len(s) <= max_chunk_chars:
            buf += s
        else:
            if buf:
                chunks.append(buf)
            buf = s
    if buf:
        chunks.append(buf)
    return chunks


def _item_to_dict(it: NewsItem | dict[str, Any]) -> dict[str, Any]:
    return asdict(it) if isinstance(it, NewsItem) else dict(it)


def _richness_score(item: dict[str, Any]) -> int:
    body_len = sum(len(p) for p in item.get("body_paragraphs", []))
    sum_len = len(item.get("summary", ""))
    return body_len * 2 + sum_len


def _format_spoken_item(item: dict[str, Any], bridge: str, max_chars: int = 340) -> BroadcastItem:
    title = item.get("title", "").strip()
    title_clean = re.sub(r"^[（(][^）)]{1,10}[）)]\s*", "", title).strip("。 ")
    body_paras: list[str] = list(item.get("body_paragraphs") or [])
    if not body_paras and item.get("summary"):
        body_paras = _split_spoken_paragraphs(item["summary"])

    spoken_paras: list[str] = [f"{bridge}{title_clean}。"]
    acc = len(spoken_paras[0])
    for p in body_paras:
        p = p.strip().rstrip(":：;；、,，")
        if not p or p == title_clean:
            continue
        if not p.endswith(("。", "！", "？")):
            p += "。"
        if acc + len(p) > max_chars and len(spoken_paras) >= 2:
            break
        spoken_paras.extend(_split_spoken_paragraphs(p, max_chunk_chars=165))
        acc += len(p)

    if len(spoken_paras) == 1:
        spoken_paras.append("目前相关方面已经发布最新通报，后续动态我们也会继续为您跟进留意。")

    chapter = re.sub(r"^(外媒|韩媒|日媒|美媒|受权发布)[：:｜|丨\s]*", "", title_clean)
    chapter = chapter[:26].rstrip(":：;；、,，\"“”‘’（(")
    return BroadcastItem(
        chapter_title=chapter,
        paragraphs=spoken_paras,
        source_note=item.get("source", ""),
    )


DAILY_BRIDGES = [
    "先来看这条重点消息：",
    "接着关注：",
    "再来看另一条值得留意的动态：",
    "把视线转向：",
    "这一板块的最后，带您关注：",
]


def build_local_daily_script(
    grouped_news: dict[str, list[NewsItem]] | dict[str, list[dict[str, Any]]],
    config: dict[str, Any],
    date_str: str | None = None,
) -> ShowScript:
    """零成本每日 15 分钟温暖女主播广播稿自动编排（配合正文深抓，内容详实不空洞）。"""
    date_str = date_str or datetime.now().strftime("%Y-%m-%d")
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    date_cn = f"{dt.year}年{dt.month}月{dt.day}日，{_weekday_cn(date_str)}"
    station_name = config["station"]["name"]
    max_per_cat = int(config["shows"]["daily"].get("max_items_per_category", 5))
    feeds_cfg = config.get("feeds", {})

    sections: list[BroadcastSection] = []
    headlines: list[str] = []

    for cat_key, cat_cfg in feeds_cfg.items():
        raw_items = [_item_to_dict(x) for x in grouped_news.get(cat_key, [])]
        # 优先选择正文最扎实的高信息量头条，同时兼顾原始时序靠前的新闻
        scored = sorted(
            enumerate(raw_items[:15]),
            key=lambda pair: (_richness_score(pair[1]) >= 180, _richness_score(pair[1]) - pair[0] * 18),
            reverse=True,
        )
        chosen = [pair[1] for pair in scored[:max_per_cat]]
        if not chosen:
            continue

        sec_items: list[BroadcastItem] = []
        for idx, item in enumerate(chosen):
            bridge = DAILY_BRIDGES[min(idx, len(DAILY_BRIDGES) - 1)]
            b_item = _format_spoken_item(item, bridge=bridge, max_chars=360)
            sec_items.append(b_item)
            if idx == 0:
                headlines.append(f"{cat_cfg.get('label', cat_key)}方面，{b_item.chapter_title}")

        sections.append(
            BroadcastSection(
                key=cat_key,
                title=cat_cfg.get("label", cat_key),
                intro_line=cat_cfg.get("intro_line", f"下面进入{cat_cfg.get('label', cat_key)}板块。"),
                items=sec_items,
            )
        )

    headlines_spoken = (
        ["先花十几秒听一下今天三大板块的核心看点：" + "；".join(headlines) + "。下面咱们一条条展开聊。"]
        if headlines
        else []
    )
    opening = (
        f"各位听众朋友，大家好，欢迎收听{station_name}。"
        f"今天是{date_cn}。{_season_tip(dt.month)}"
        "在接下来的十五分钟里，我陪您一边开车，一边梳理今天国内时政、国际风云和科技前沿最值得关注的大事。"
    )
    closing = (
        f"好了，以上就是今天{dt.month}月{dt.day}日{station_name}的全部内容。"
        "感谢您这一路的收听陪伴。开车在外，保持好车距与心情，祝您今天出行平安顺心，我们明天同一时间再会。"
    )
    top_label = sections[0].items[0].chapter_title[:16] if sections and sections[0].items else "每日要闻"
    return ShowScript(
        episode_id=f"{date_str}_daily",
        show_type="daily",
        title=f"{config['shows']['daily']['title_prefix']} | {date_str} {top_label}",
        date_str=date_str,
        description="每日十五分钟行途新闻广播：涵盖国内要闻、国际风云与科技人工智能前沿动态。",
        opening_greeting=opening,
        headlines_preview=headlines_spoken,
        sections=sections,
        closing_signoff=closing,
    )


def build_local_weekly_script(
    archive_news: dict[str, list[dict[str, Any]]],
    config: dict[str, Any],
    date_str: str | None = None,
) -> ShowScript:
    """零成本每周 1 小时深度汇总复盘自动编排（基于过去 7 天归档新闻库）。"""
    date_str = date_str or datetime.now().strftime("%Y-%m-%d")
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    station_name = config["station"]["name"]
    feeds_cfg = config.get("feeds", {})

    sections: list[BroadcastSection] = []
    overview_points: list[str] = []

    for cat_key, cat_cfg in feeds_cfg.items():
        raw_items = archive_news.get(cat_key, [])
        if not raw_items:
            continue
        # 按内容丰富度选出一周最具代表性的 12 条深度报道，总计约 36 条（约 45-60 分钟）
        chosen = sorted(raw_items, key=_richness_score, reverse=True)[:12]
        sec_items: list[BroadcastItem] = []
        for idx, item in enumerate(chosen):
            day_tag = item.get("archive_date", "")
            day_prefix = f"回顾{day_tag[5:].replace('-', '月')}日的重点动态：" if day_tag else "继续回顾本周要闻："
            if idx == 0:
                bridge = f"首先带您盘点本周这一领域的头号焦点："
            elif idx == 6:
                bridge = "如果您正在跑长途，记得适时进服务区活动休息。咱们接着往下听，" + day_prefix
            else:
                bridge = day_prefix
            b_item = _format_spoken_item(item, bridge=bridge, max_chars=520)
            sec_items.append(b_item)
            if idx < 2:
                overview_points.append(b_item.chapter_title)

        sections.append(
            BroadcastSection(
                key=cat_key,
                title=f"本周{cat_cfg.get('label', cat_key)}复盘",
                intro_line=f"接下来进入本周{cat_cfg.get('label', cat_key)}深度盘点，一共为您梳理了{len(sec_items)}条最具脉络价值的核心事件。",
                items=sec_items,
            )
        )

    opening = (
        f"各位听众朋友，大家好，欢迎收听{station_name}每周深度复盘。"
        f"今天是{dt.year}年{dt.month}月{dt.day}日，{_weekday_cn(date_str)}。"
        "忙碌了一周，这一期我们将放慢节奏，用将近一个小时的时间，把过去七天国内外时政、全球局势以及科技人工智能领域的重磅脉络为您串成一条清晰的主线。"
        "节目已经为您划分好完整章节，无论是周五下班归途、周末跑高速，还是分几段通勤，CarPlay 都会自动记住您的进度。"
    )
    headlines_spoken = (
        ["先来预览一下本周最值得记住的几个大事件：" + "；".join(overview_points[:6]) + "。下面我们按板块逐一展开复盘。"]
        if overview_points
        else []
    )
    closing = (
        f"以上就是本期{station_name}一周深度复盘的全部内容。"
        "希望这一小时的梳理，能帮您在车厢里把这一周的世界脉络看得更透彻。祝您新的一周工作顺心、一路平安，我们明天早报再会。"
    )
    return ShowScript(
        episode_id=f"{date_str}_weekly",
        show_type="weekly",
        title=f"{config['shows']['weekly']['title_prefix']} | {date_str} 一周国内外与科技深度盘点",
        date_str=date_str,
        description="每周一小时行途深度复盘：系统汇总本周国内要闻、国际局势与科技前沿核心脉络，支持 CarPlay 分章续播。",
        opening_greeting=opening,
        headlines_preview=headlines_spoken,
        sections=sections,
        closing_signoff=closing,
    )


def _extract_topic_keywords(title: str) -> list[str]:
    """提取标题中有辨识度的中文词组/专有名词用于热点专题自动聚类。"""
    stop = {
        "中国", "美国", "今日", "今天", "最新", "消息", "发布", "公布", "宣布", "表示",
        "方面", "问题", "发展", "举行", "开幕", "正式", "今年", "全国", "全球", "国际",
        "世界", "国内", "我国", "公司", "企业", "市场", "回应", "报道", "外媒", "工作",
        "开展", "进行", "成为", "重要", "继续", "实现", "推动", "持续", "已经", "相关",
        "专题", "观察", "动态", "消息称", "受权发布",
    }
    cleaned = re.sub(r"[丨｜|·—\-]+", " ", title)
    # 优先识别高价值领域关键词，再辅以 2-3 字词段聚类
    priority_terms = [
        "人工智能", "大模型", "智能体", "智能机器人", "具身智能", "芯片", "半导体", "存储芯片",
        "新能源", "新能源汽车", "自动驾驶", "折叠屏", "苹果", "华为", "英伟达", "特斯拉",
        "DeepSeek", "空间站", "神舟", "非遗", "中东", "以色列", "西班牙大选", "俄乌",
        "关税", "A股", "医保", "广州车展", "马斯克", "三星", "跨境赌博", "核电",
    ]
    found = [t for t in priority_terms if t.lower() in cleaned.lower()]
    if found:
        return found
    tokens = re.findall(r"[\u4e00-\u9fa5]{2,4}|[A-Za-z][A-Za-z0-9+.-]{2,}", cleaned)
    return [t for t in tokens if t not in stop and not t.isdigit()]


def build_local_special_script(
    archive_news: dict[str, list[dict[str, Any]]],
    config: dict[str, Any],
    date_str: str | None = None,
    topic: str | None = None,
    recent_special_titles: list[str] | None = None,
) -> ShowScript:
    """零成本热点专题报道自动编排（优先聚类本周高频核心议题并展开 10-15 分钟深度播报）。"""
    date_str = date_str or datetime.now().strftime("%Y-%m-%d")
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    station_name = config["station"]["name"]
    recent_special_titles = recent_special_titles or []

    all_items: list[dict[str, Any]] = []
    for cat_items in archive_news.values():
        all_items.extend(cat_items)

    chosen_topic = (topic or "").strip()
    matched: list[dict[str, Any]] = []

    if chosen_topic:
        kws = _extract_topic_keywords(chosen_topic) or [chosen_topic]
        matched = [
            it for it in all_items
            if any(k.lower() in (it.get("title", "") + it.get("summary", "")).lower() for k in kws)
        ]
    else:
        kw_counter: Counter[str] = Counter()
        kw_to_items: dict[str, list[dict[str, Any]]] = {}
        for it in all_items:
            title_and_sum = f"{it.get('title', '')} {it.get('summary', '')[:120]}"
            for kw in set(_extract_topic_keywords(title_and_sum)):
                # 按条目内容扎实度加权，优先挑出能撑起 10-15 分钟专题的实质大事件
                weight = 3 if _richness_score(it) >= 220 else 1
                kw_counter[kw] += weight
                kw_to_items.setdefault(kw, []).append(it)
        for kw, _ in kw_counter.most_common(30):
            cand = kw_to_items[kw]
            if len(cand) < 2:
                continue
            if any(kw in prev for prev in recent_special_titles):
                continue
            chosen_topic = kw
            matched = cand
            break

    if not matched:
        matched = sorted(all_items, key=_richness_score, reverse=True)[:8]
        chosen_topic = chosen_topic or (matched[0]["title"][:14] if matched else "近期热点深度观察")
    else:
        matched = sorted(matched, key=_richness_score, reverse=True)[:8]

    items_part1 = [
        _format_spoken_item(it, bridge=("首先回到核心现场：" if i == 0 else "再看另一条关键进展："), max_chars=650)
        for i, it in enumerate(matched[:4])
    ]
    items_part2 = [
        _format_spoken_item(it, bridge=("换个角度看相关延伸：" if i == 0 else "与此同时："), max_chars=620)
        for i, it in enumerate(matched[4:8])
    ]

    sections = [
        BroadcastSection(
            key="special_core",
            title="事件脉络与核心现场",
            intro_line=f"今天的热点专题，我们聚焦「{chosen_topic}」，先带您完整回溯这件事的关键脉络。",
            items=items_part1,
        )
    ]
    if items_part2:
        sections.append(
            BroadcastSection(
                key="special_extend",
                title="多维关联与深层影响",
                intro_line=f"把视线稍微拉远，我们再看看围绕「{chosen_topic}」引发的连锁反应和深层影响。",
                items=items_part2,
            )
        )

    opening = (
        f"各位听众朋友，大家好，欢迎收听{station_name}热点专题报道。"
        f"今天是{dt.year}年{dt.month}月{dt.day}日。日常早报节奏快，很多大事件只能点到为止，"
        f"今天这期专题，我们专门把镜头对准近期热度极高的焦点话题——{chosen_topic}，带您在车厢里一次听明白前因后果。"
    )
    closing = (
        f"以上就是本期关于{chosen_topic}的热点专题报道。"
        "关于这个话题的后续演变，我们也会在每天的行途新闻早报里持续为您追踪。祝您一路平稳顺心，下期专题再见。"
    )
    return ShowScript(
        episode_id=f"{date_str}_special",
        show_type="special",
        title=f"{config['shows']['special']['title_prefix']} | {date_str} 聚焦「{chosen_topic}」",
        date_str=date_str,
        description=f"行途热点专题深度报道：围绕「{chosen_topic}」整合多方资讯，深度拆解前因后果与现实影响。",
        opening_greeting=opening,
        headlines_preview=[f"本期专题聚焦「{chosen_topic}」，共梳理了{len(matched)}条相关重磅信息，带您从核心现场一直聊到后续走向。"],
        sections=sections,
        closing_signoff=closing,
    )


BROADCAST_SYSTEM_PROMPT = """你是一位既有国家广电专业功底、又极具真人温度的资深车载电台女主播（晓晓，风格接近央广资深新闻女主播与经典温暖交通广播老搭档的结合）。
请严格遵守“有温度的车载广播稿”写作规范：
1. 说人话、有陪伴感：像是坐在副驾跟老朋友聊今天的大事，绝不照搬公文和新闻通稿。适当使用自然口语连接与视角切换（如“说白了”、“聊到这儿咱们换个角度看”、“开车的朋友可能更有感触”），开场和结尾有温和真诚的问候与行车关切。
2. 听觉节奏松弛有度：多用呼吸感强的短句和递进句，避免一连串超过 40 字的书面定语长句；禁止出现任何网址、括号注释、Markdown符号、编号列表或生僻英文缩写。
3. 信息扎实不注水：每条新闻依然保持干练专业（核心事实 → 背后脉络 → 与普通人/行业的真实关系），温暖但不油腻、不鸡汤、绝无广告口吻。
4. 严格输出合法 JSON，字段完全匹配要求的 schema。"""


def _call_llm_json(llm_cfg: dict[str, Any], api_key: str, user_prompt: str) -> dict[str, Any]:
    url = llm_cfg["api_base"].rstrip("/") + "/chat/completions"
    payload = {
        "model": llm_cfg["model"],
        "temperature": llm_cfg.get("temperature", 0.45),
        "messages": [
            {"role": "system", "content": BROADCAST_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    with httpx.Client(timeout=240.0) as client:
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()

    if content.startswith("```"):
        content = content.split("\n", 1)[1]
        if content.endswith("```"):
            content = content.rsplit("```", 1)[0]
    return json.loads(content)


def generate_script_with_llm(
    grouped_news: dict[str, list[dict[str, Any]]],
    config: dict[str, Any],
    show_type: str = "daily",
    date_str: str | None = None,
    topic: str | None = None,
) -> ShowScript:
    """调用任意 OpenAI 兼容大模型 API 自动撰写专业广播稿（周评自动分章深度撰稿，支持长达 1 小时节目）。"""
    llm_cfg = config.get("llm", {})
    api_key = os.getenv(llm_cfg.get("api_key_env", "RADIO_LLM_API_KEY"), "").strip()
    if not api_key:
        raise RuntimeError(
            f"未检测到环境变量 {llm_cfg.get('api_key_env', 'RADIO_LLM_API_KEY')}，请配置后再启用 AI 主编模式。"
        )

    date_str = date_str or datetime.now().strftime("%Y-%m-%d")
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    date_cn = f"{dt.year}年{dt.month}月{dt.day}日（{_weekday_cn(date_str)}）"
    show_cfg = config["shows"][show_type]
    station_name = config["station"]["name"]

    # 周评 1 小时模式：按板块分 3 次调用大模型深写（每板块约 4500-5000 字），真正达到 ~55-60 分钟深度复盘！
    if show_type == "weekly":
        all_sections: list[BroadcastSection] = []
        highlights: list[str] = []
        feeds_cfg = config.get("feeds", {})
        for cat_key, cat_cfg in feeds_cfg.items():
            cat_items = grouped_news.get(cat_key, [])[:16]
            if not cat_items:
                continue
            blob = "\n".join(
                f"- [{it.get('archive_date','')}|{it.get('source','')}] {it.get('title','')}：{it.get('summary','')}"
                for it in cat_items
            )
            prompt = f"""电台名称：{station_name}（每周 1 小时深度复盘节目）
日期：{date_cn}
当前撰写篇章：{cat_cfg.get('label', cat_key)}一周深度汇总分析（目标约 4500-5200 汉字，娓娓道来、有深度、有因果串联与趋势研判）。
原始新闻素材：
{blob}

严格返回 JSON：
{{
  "intro_line": "本篇章温润自然的导语（50-90字）",
  "highlight": "本篇章一句话精华提要",
  "items": [
    {{
      "chapter_title": "章节标题（18字内）",
      "paragraphs": ["详实播音段落1", "脉络拆解段落2", "现实影响与前瞻段落3"],
      "source_note": "综合消息"
    }}
  ]
}}"""
            part = _call_llm_json(llm_cfg, api_key, prompt)
            highlights.append(part.get("highlight", cat_cfg.get("label", cat_key)))
            all_sections.append(
                BroadcastSection(
                    key=cat_key,
                    title=f"本周{cat_cfg.get('label', cat_key)}深度复盘",
                    intro_line=part.get("intro_line", ""),
                    items=[
                        BroadcastItem(
                            chapter_title=it["chapter_title"],
                            paragraphs=it["paragraphs"],
                            source_note=it.get("source_note", ""),
                        )
                        for it in part.get("items", [])
                    ],
                )
            )
        return ShowScript(
            episode_id=f"{date_str}_weekly",
            show_type="weekly",
            title=f"{show_cfg['title_prefix']} | {date_str} 一周国内外与科技深度复盘",
            date_str=date_str,
            description="每周一小时行途深度分析：分国内、国际与科技三大篇章串联一周重磅脉络。",
            opening_greeting=(
                f"各位听众朋友，周末好，欢迎收听{station_name}每周深度复盘。今天是{date_cn}。"
                "接下来大约一个小时的时间，我陪您把过去七天最关键的中国与世界脉络彻底聊透。"
            ),
            headlines_preview=["先来看本周三大核心主线：" + "；".join(highlights) + "。下面我们从容展开。"],
            sections=all_sections,
            closing_signoff=(
                f"以上就是本期{station_name}一周深度复盘的全部内容。感谢您这一小时的相伴，"
                "祝您新的一周顺心顺意、一路平安，我们明天早报再会。"
            ),
        )

    # daily (15 min) 与 special (15 min)
    target_chars = int(show_cfg["target_chars"])
    news_digest_lines = []
    for cat, items in grouped_news.items():
        news_digest_lines.append(f"=== 分类: {cat} ===")
        for it in items[:12]:
            extra = " ".join(it.get("body_paragraphs", [])[:2])
            detail = extra if len(extra) > len(it.get("summary", "")) else it.get("summary", "")
            news_digest_lines.append(f"- [{it.get('source','')}] {it.get('title','')}：{detail[:360]}")
    news_blob = "\n".join(news_digest_lines)

    type_instruction = (
        f"撰写一期约 {show_cfg['target_minutes']} 分钟（目标约 {target_chars} 汉字）的每日新闻早报，"
        "固定分为 domestic（国内要闻）、international（国际风云）、tech（科技与AI前沿）三大板块，每板块精选 4-5 条核心新闻，温暖口语化播报与精炼评述。"
        if show_type == "daily"
        else f"围绕热点专题「{topic or '本周最热核心焦点'}」撰写一期约 {show_cfg['target_minutes']} 分钟（目标约 {target_chars} 汉字）的广播专题深度报道，分「核心现场」「多维拆解」「深层影响与前瞻」三个章节层层剖析。"
    )

    user_prompt = f"""电台名称：{station_name}
播音日期：{date_cn}
任务要求：{type_instruction}

原始新闻素材：
{news_blob}

请严格返回 JSON 对象（不要用 markdown 代码块包裹）：
{{
  "title": "本期节目标题",
  "description": "一句话节目简介",
  "opening_greeting": "温暖自然的开场问候与电台呼号（约60-90字）",
  "headlines_preview": ["今日提要"],
  "sections": [
    {{
      "key": "domestic",
      "title": "国内要闻",
      "intro_line": "自然温暖的板块导语",
      "items": [
        {{
          "chapter_title": "精炼章节标题（18字内，显示在CarPlay屏幕上）",
          "paragraphs": ["第一段播音稿", "第二段事实与脉络", "第三段人情味解读"],
          "source_note": "消息来源"
        }}
      ]
    }}
  ],
  "closing_signoff": "温暖贴心的结束语与行车祝愿（约55-80字）"
}}"""

    data = _call_llm_json(llm_cfg, api_key, user_prompt)
    sections = [
        BroadcastSection(
            key=s["key"],
            title=s["title"],
            intro_line=s.get("intro_line", ""),
            items=[
                BroadcastItem(
                    chapter_title=it["chapter_title"],
                    paragraphs=it["paragraphs"],
                    source_note=it.get("source_note", ""),
                )
                for it in s.get("items", [])
            ],
        )
        for s in data.get("sections", [])
    ]
    return ShowScript(
        episode_id=f"{date_str}_{show_type}",
        show_type=show_type,
        title=data["title"],
        date_str=date_str,
        description=data.get("description", ""),
        opening_greeting=data["opening_greeting"],
        headlines_preview=data.get("headlines_preview", []),
        sections=sections,
        closing_signoff=data["closing_signoff"],
    )
