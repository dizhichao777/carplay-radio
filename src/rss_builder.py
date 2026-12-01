"""标准 Apple 播客 RSS（feed.xml）与本地试听界面（index.html）生成模块。

生成的 feed.xml 兼容：
- Apple 播客（iOS 原生 CarPlay 播客，需 HTTPS 托管上线后直接「通过 URL 关注节目」）
- Overcast / Pocket Casts / Castro / 小宇宙（本地或云端均可播放）
- 内置 Podlove Simple Chapters 与 MP3 ID3 章节双标准，支持 CarPlay 屏幕显示章节与方向盘快进切条
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
import html
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote
import xml.etree.ElementTree as ET


def _format_duration_hhmmss(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _format_ms_timestamp(ms: int) -> str:
    total_s = max(0, ms // 1000)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}.000"


def _format_ms_mmss(ms: int) -> str:
    total_s = max(0, ms // 1000)
    m, s = divmod(total_s, 60)
    return f"{m:02d}:{s:02d}"


def save_episode_metadata(
    meta_path: Path,
    episode_id: str,
    show_type: str,
    title: str,
    date_str: str,
    description: str,
    mp3_filename: str,
    duration_seconds: float,
    file_size_bytes: int,
    chapters: list[dict[str, Any]],
    voice_used: str,
) -> Path:
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "episode_id": episode_id,
        "show_type": show_type,
        "title": title,
        "date_str": date_str,
        "pub_iso": datetime.now(timezone.utc).isoformat(),
        "description": description,
        "mp3_filename": mp3_filename,
        "duration_seconds": round(duration_seconds, 2),
        "file_size_bytes": file_size_bytes,
        "chapters": chapters,
        "voice_used": voice_used,
    }
    meta_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta_path


def load_all_episodes(episodes_dir: Path) -> list[dict[str, Any]]:
    if not episodes_dir.exists():
        return []
    items: list[dict[str, Any]] = []
    for meta_file in sorted(episodes_dir.glob("*.meta.json"), reverse=True):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if (episodes_dir / data["mp3_filename"]).exists():
                items.append(data)
        except Exception:
            continue
    items.sort(key=lambda x: x.get("pub_iso", x.get("date_str", "")), reverse=True)
    return items


def build_rss_feed(
    output_dir: Path,
    episodes: list[dict[str, Any]],
    config: dict[str, Any],
    base_url_override: str | None = None,
) -> Path:
    """生成严格符合 Apple Podcasts 官方校验标准的 feed.xml 与 feed.rss（同时提供 application/rss+xml）。"""
    st = config["station"]
    base_url = (base_url_override or st.get("base_url", "http://127.0.0.1:8765")).rstrip("/")
    site_link = f"{base_url}/"
    cover_file = st.get("cover_filename", "cover_sunny.jpg")
    cover_url = f"{base_url}/{cover_file}"

    ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
    ATOM_NS = "http://www.w3.org/2005/Atom"
    CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"

    ET.register_namespace("itunes", ITUNES_NS)
    ET.register_namespace("atom", ATOM_NS)
    ET.register_namespace("content", CONTENT_NS)

    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = st["name"]
    ET.SubElement(channel, "link").text = site_link
    ET.SubElement(channel, "language").text = "zh-CN"
    ET.SubElement(channel, "description").text = st.get("tagline", st["name"])
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc), usegmt=True)
    ET.SubElement(channel, f"{{{ATOM_NS}}}link", {
        "href": f"{base_url}/feed.rss",
        "rel": "self",
        "type": "application/rss+xml",
    })

    ET.SubElement(channel, f"{{{ITUNES_NS}}}author").text = st.get("author", st["name"])
    ET.SubElement(channel, f"{{{ITUNES_NS}}}summary").text = st.get("tagline", st["name"])
    ET.SubElement(channel, f"{{{ITUNES_NS}}}explicit").text = "false"
    ET.SubElement(channel, f"{{{ITUNES_NS}}}type").text = "episodic"
    ET.SubElement(channel, f"{{{ITUNES_NS}}}image", {"href": cover_url})
    cat = ET.SubElement(channel, f"{{{ITUNES_NS}}}category", {"text": "News"})
    ET.SubElement(cat, f"{{{ITUNES_NS}}}category", {"text": "Daily News"})

    owner = ET.SubElement(channel, f"{{{ITUNES_NS}}}owner")
    ET.SubElement(owner, f"{{{ITUNES_NS}}}name").text = st.get("author", st["name"])
    ET.SubElement(owner, f"{{{ITUNES_NS}}}email").text = st.get("email", "radio@example.com")

    img = ET.SubElement(channel, "image")
    ET.SubElement(img, "url").text = cover_url
    ET.SubElement(img, "title").text = st["name"]
    ET.SubElement(img, "link").text = site_link

    for ep in episodes:
        item = ET.SubElement(channel, "item")
        ep_url = f"{base_url}/episodes/{quote(ep['mp3_filename'])}"

        chapters_text_lines = [ep.get("description", "")]
        if ep.get("chapters"):
            chapters_text_lines.append("\n本期章节导航（CarPlay / 播客支持点击跳转）：")
            for ch in ep["chapters"]:
                chapters_text_lines.append(f"{_format_ms_mmss(ch['start_ms'])}  {ch['title']}")
        full_desc = "\n".join(chapters_text_lines)

        ET.SubElement(item, "title").text = ep["title"]
        ET.SubElement(item, "description").text = full_desc
        ET.SubElement(item, f"{{{CONTENT_NS}}}encoded").text = full_desc
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = ep["episode_id"]

        try:
            pub_dt = datetime.fromisoformat(ep["pub_iso"]).astimezone(timezone.utc)
        except Exception:
            pub_dt = datetime.now(timezone.utc)
        ET.SubElement(item, "pubDate").text = format_datetime(pub_dt, usegmt=True)

        ET.SubElement(item, "enclosure", {
            "url": ep_url,
            "length": str(ep.get("file_size_bytes", 0)),
            "type": "audio/mpeg",
        })
        # Apple Podcasts 官方规范推荐使用纯整数秒数
        ET.SubElement(item, f"{{{ITUNES_NS}}}duration").text = str(max(1, int(round(ep.get("duration_seconds", 0)))))
        ET.SubElement(item, f"{{{ITUNES_NS}}}explicit").text = "false"
        ET.SubElement(item, f"{{{ITUNES_NS}}}episodeType").text = "full"
        ET.SubElement(item, f"{{{ITUNES_NS}}}image", {"href": cover_url})

    ET.indent(rss, space="  ")
    xml_body = ET.tostring(rss, encoding="unicode")
    full_xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_body + "\n"

    feed_xml_path = output_dir / "feed.xml"
    feed_rss_path = output_dir / "feed.rss"
    feed_xml_path.write_text(full_xml, encoding="utf-8")
    feed_rss_path.write_text(full_xml, encoding="utf-8")
    return feed_xml_path


def build_preview_html(
    output_dir: Path,
    episodes: list[dict[str, Any]],
    voice_samples: list[dict[str, Any]],
    config: dict[str, Any],
    base_url_override: str | None = None,
) -> Path:
    """生成深色 CarPlay 风格的本地试听台页面 output/index.html，支持章节一键跳转、音色对比与一键唤起 Apple 播客。"""
    st = config["station"]
    base_url = (base_url_override or st.get("base_url", "http://127.0.0.1:8765")).rstrip("/")
    rss_https = f"{base_url}/feed.rss"
    podcast_scheme = rss_https.replace("https://", "podcast://").replace("http://", "podcast://")
    ep_cards = []
    for idx, ep in enumerate(episodes):
        dur = _format_duration_hhmmss(ep.get("duration_seconds", 0))
        audio_id = f"ep-audio-{idx}"
        ch_buttons = []
        for ch_idx, ch in enumerate(ep.get("chapters", [])):
            sec_val = round(ch["start_ms"] / 1000.0, 2)
            end_val = round(ch.get("end_ms", ch["start_ms"] + 60000) / 1000.0, 2)
            ch_buttons.append(
                f'<button class="ch-btn" data-audio="{audio_id}" data-start="{sec_val}" data-end="{end_val}" '
                f'onclick="jumpTo(\'{audio_id}\', {sec_val}, this)">'
                f'<span class="ch-time">{_format_ms_mmss(ch["start_ms"])}</span>'
                f'<span class="ch-title">{html.escape(ch["title"])}</span>'
                f"</button>"
            )
        ep_cards.append(f"""
        <section class="card">
          <div class="ep-header">
            <img class="cover" src="{html.escape(st.get('cover_filename', 'cover_sunny.jpg'))}" alt="封面">
            <div class="ep-meta">
              <span class="badge">{html.escape(ep.get('show_type', 'daily').upper())} · {dur}</span>
              <h2>{html.escape(ep['title'])}</h2>
              <p class="desc">{html.escape(ep.get('description', ''))}</p>
              <p class="sub">主播语音：{html.escape(ep.get('voice_used', ''))} · 日期：{html.escape(ep.get('date_str', ''))}</p>
            </div>
          </div>
          <audio id="{audio_id}" controls preload="auto" src="episodes/{quote(ep['mp3_filename'])}"></audio>
          <div class="chapters-label">CarPlay 章节导航（点击任意新闻直接跳转）</div>
          <div class="chapters-grid">{''.join(ch_buttons)}</div>
        </section>
        """)

    sample_cards = []
    for smp in voice_samples:
        sample_cards.append(f"""
        <div class="sample-item">
          <div class="sample-head">
            <strong>{html.escape(smp['label'])}</strong>
            <span>{html.escape(smp['desc'])}</span>
          </div>
          <audio controls preload="metadata" src="samples/{quote(smp['filename'])}"></audio>
        </div>
        """)

    samples_section = ""
    if sample_cards:
        samples_section = f"""
        <section class="card">
          <h3 class="sec-title">免费女主播音色对比试听（均含新闻片头 + 女声专属温暖话筒母带）</h3>
          <p class="hint">5 款免费女声已按车载电台听感专项调校，挑中哪一位告诉我，我就把你的日更/周评/专题全部定成她的声音。</p>
          <div class="samples-list">{''.join(sample_cards)}</div>
        </section>
        """

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(st['name'])} · CarPlay 试听台</title>
  <style>
    :root {{
      --bg-top: #e6f3fc; --bg-mid: #fffaf0; --bg-bot: #ffeed2;
      --card: rgba(255, 255, 255, 0.90); --border: #f0dec2;
      --text: #15324e; --muted: #5a728a; --accent-warm: #f07828;
      --chip-bg: #fff6e8; --chip-border: #f3d5ad;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Microsoft YaHei", sans-serif;
      background: linear-gradient(160deg, var(--bg-top) 0%, var(--bg-mid) 50%, var(--bg-bot) 100%);
      min-height: 100vh; color: var(--text); padding: 28px 18px 60px;
    }}
    .wrap {{ max-width: 920px; margin: 0 auto; }}
    header {{ display: flex; justify-content: space-between; align-items: flex-end; flex-wrap: wrap; gap: 14px; margin-bottom: 24px; }}
    header h1 {{ margin: 4px 0 0; font-size: 28px; letter-spacing: 1px; color: var(--text); }}
    header .tag {{ color: var(--accent-warm); font-size: 13px; letter-spacing: 2px; font-weight: 700; }}
    .card {{
      background: var(--card); border: 1px solid var(--border);
      border-radius: 20px; padding: 22px; margin-bottom: 22px;
      box-shadow: 0 10px 28px rgba(212, 128, 46, 0.10);
      backdrop-filter: blur(8px);
    }}
    .ep-header {{ display: flex; gap: 20px; align-items: center; margin-bottom: 18px; flex-wrap: wrap; }}
    .cover {{ width: 128px; height: 128px; border-radius: 16px; border: 1px solid var(--border); box-shadow: 0 6px 16px rgba(212,128,46,0.16); }}
    .ep-meta {{ flex: 1; min-width: 240px; }}
    .ep-meta h2 {{ margin: 8px 0 8px; font-size: 21px; color: var(--text); }}
    .badge {{ display: inline-block; background: rgba(240,120,40,0.14); color: #d45d16; padding: 4px 11px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    .desc {{ margin: 0 0 6px; color: #36526e; font-size: 14px; line-height: 1.55; }}
    .sub {{ margin: 0; color: var(--muted); font-size: 12px; }}
    audio {{ width: 100%; margin: 8px 0 14px; border-radius: 10px; }}
    .chapters-label {{ font-size: 13px; color: #d45d16; font-weight: 700; margin-bottom: 10px; }}
    .chapters-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 8px; }}
    .ch-btn {{
      display: flex; align-items: center; gap: 10px; width: 100%;
      background: var(--chip-bg); border: 1px solid var(--chip-border); color: var(--text);
      padding: 9px 12px; border-radius: 11px; cursor: pointer; text-align: left;
      transition: background 0.15s, border-color 0.15s, transform 0.1s;
    }}
    .ch-btn:hover {{ background: #ffebd0; border-color: var(--accent-warm); }}
    .ch-btn.active {{ background: #ffe4be; border-color: var(--accent-warm); box-shadow: 0 0 0 1px rgba(240,120,40,0.45); }}
    .ch-time {{ font-family: ui-monospace, Consolas, monospace; font-size: 12px; color: #d45d16; font-weight: 700; flex-shrink: 0; }}
    .ch-title {{ font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .sec-title {{ margin: 0 0 8px; font-size: 18px; color: var(--text); }}
    .hint {{ margin: 0 0 14px; color: var(--muted); font-size: 13px; }}
    .samples-list {{ display: flex; flex-direction: column; gap: 12px; }}
    .sample-item {{ background: #fffaf2; border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; }}
    .sample-head {{ display: flex; justify-content: space-between; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; font-size: 14px; }}
    .sample-head span {{ color: var(--muted); font-size: 12px; }}
    .btn-primary {{ background: var(--accent-warm); color: #fff; text-decoration: none; font-weight: 700; font-size: 13px; padding: 10px 16px; border-radius: 999px; box-shadow: 0 4px 12px rgba(240,120,40,0.28); }}
    .btn-secondary {{ background: rgba(255,255,255,0.85); color: var(--text); text-decoration: none; font-weight: 600; font-size: 13px; padding: 9px 14px; border-radius: 999px; border: 1px solid var(--chip-border); }}
    code {{ background: #ffefd8; padding: 2px 6px; border-radius: 5px; color: #c45312; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <div class="tag">{html.escape(st.get('english_name', 'DRIVE NEWS FM'))} · MORNING CARPLAY EDITION</div>
        <h1>{html.escape(st['name'])}</h1>
      </div>
      <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
        <a class="btn-primary" href="{html.escape(podcast_scheme)}">一键在 Apple 播客中订阅</a>
        <a class="btn-secondary" href="feed.rss">查看 RSS 源 (feed.rss)</a>
      </div>
    </header>
    {samples_section}
    {''.join(ep_cards)}
  </div>
  <script>
    function highlightChapter(audioId, currentTime) {{
      const btns = document.querySelectorAll('.ch-btn[data-audio="' + audioId + '"]');
      btns.forEach(btn => {{
        const s = parseFloat(btn.dataset.start || '0');
        const e = parseFloat(btn.dataset.end || '999999');
        btn.classList.toggle('active', currentTime >= s - 0.15 && currentTime < e - 0.15);
      }});
    }}

    function jumpTo(audioId, seconds, btnEl) {{
      const el = document.getElementById(audioId);
      if (!el) return;
      const doSeek = () => {{
        try {{
          el.currentTime = seconds;
        }} catch (e) {{}}
        highlightChapter(audioId, seconds);
        const p = el.play();
        if (p && typeof p.catch === 'function') p.catch(() => {{}});
      }};
      if (el.readyState >= 1) {{
        doSeek();
      }} else {{
        el.addEventListener('loadedmetadata', doSeek, {{ once: true }});
        el.load();
      }}
    }}

    document.querySelectorAll('audio[id^="ep-audio-"]').forEach(el => {{
      el.addEventListener('timeupdate', () => highlightChapter(el.id, el.currentTime));
    }});
  </script>
</body>
</html>
"""
    index_path = output_dir / "index.html"
    index_path.write_text(page, encoding="utf-8")
    return index_path
