"""行途新闻广播 - 私人 CarPlay 新闻电台命令行入口。

常用命令：
  python main.py fetch                         # 抓取今日实时新闻并归档
  python main.py generate --type daily         # 生成一期日更节目（默认零成本，配置 API Key 自动启用 AI 主编）
  python main.py render-script --script <json> # 直接将精编 JSON 播音稿合成为完整电台 MP3
  python main.py voice-samples                 # 生成 3 位候选主播的 25 秒电台音色对比小样
  python main.py build-feed                    # 重新生成播客 RSS (feed.xml) 与本地试听页 (index.html)
  python main.py serve --port 8765             # 启动本地/局域网试听与 RSS 预览服务（手机同 Wi-Fi 可直接打开听）
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import tempfile
from typing import Any

import yaml

from src.audio_mixer import mix_episode, mix_voice_sample
from src.cover_art import generate_cover_art
from src.news_fetcher import fetch_all_news, load_recent_archives, save_archive
from src.rss_builder import (
    build_preview_html,
    build_rss_feed,
    load_all_episodes,
    save_episode_metadata,
)
from src.script_writer import (
    ShowScript,
    build_local_daily_script,
    build_local_special_script,
    build_local_weekly_script,
    generate_script_with_llm,
)
from src.sound_design import ensure_sound_assets
from src.tts_engine import AUDITION_VOICES, synthesize_batch, synthesize_segment


ROOT = Path(__file__).resolve().parent
ASSETS_DIR = ROOT / "assets" / "sounds"
DATA_DIR = ROOT / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
SCRIPTS_DIR = DATA_DIR / "scripts"
OUTPUT_DIR = ROOT / "output"
EPISODES_DIR = OUTPUT_DIR / "episodes"
SAMPLES_DIR = OUTPUT_DIR / "samples"
COVER_PATH = OUTPUT_DIR / "cover_sunny.jpg"


def load_config() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def _ensure_assets(config: dict[str, Any], force_sounds: bool = False) -> tuple[dict[str, Path], Path]:
    import shutil
    sounds = ensure_sound_assets(ASSETS_DIR, force=force_sounds)
    st = config["station"]
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    bundled_cover = ROOT / "assets" / "cover_sunny.jpg"
    if bundled_cover.exists():
        shutil.copy2(bundled_cover, COVER_PATH)
    elif not COVER_PATH.exists():
        generate_cover_art(
            out_path=COVER_PATH,
            station_name=st["name"],
            english_name=st.get("english_name", "DRIVE NEWS FM"),
        )
    return sounds, COVER_PATH


def _collect_tts_jobs(script: ShowScript, work_dir: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    tts_cfg = config["tts"]
    hl_rate = tts_cfg.get("headline_rate", tts_cfg.get("rate", "+2%"))
    jobs: list[dict[str, Any]] = [
        {"id": "opening", "text": script.opening_greeting, "out_path": work_dir / "opening.mp3"},
    ]
    for idx, line in enumerate(script.headlines_preview):
        jobs.append({
            "id": f"headline_{idx}",
            "text": line,
            "rate": hl_rate,
            "out_path": work_dir / f"headline_{idx}.mp3",
        })
    for s_idx, sec in enumerate(script.sections):
        if sec.intro_line:
            jobs.append({
                "id": f"sec_{s_idx}_intro",
                "text": sec.intro_line,
                "out_path": work_dir / f"sec_{s_idx}_intro.mp3",
            })
        for i_idx, item in enumerate(sec.items):
            for p_idx, para in enumerate(item.paragraphs):
                if para.strip():
                    jobs.append({
                        "id": f"sec_{s_idx}_item_{i_idx}_p_{p_idx}",
                        "text": para,
                        "out_path": work_dir / f"sec_{s_idx}_item_{i_idx}_p_{p_idx}.mp3",
                    })
    jobs.append({"id": "closing", "text": script.closing_signoff, "out_path": work_dir / "closing.mp3"})
    return jobs


async def render_script_to_episode(
    script: ShowScript,
    config: dict[str, Any],
    voice_override: str | None = None,
    force_sounds: bool = False,
) -> tuple[Path, float]:
    """将结构化播音稿渲染为完整 CarPlay 广播 MP3，并更新 RSS 订阅源。"""
    sounds, cover_path = _ensure_assets(config, force_sounds=force_sounds)
    tts_cfg = config["tts"]
    provider = tts_cfg.get("provider", "edge")
    voice = voice_override or tts_cfg.get("voice", "zh-CN-YunjianNeural")
    rate = tts_cfg.get("rate", "-1%")
    pitch = tts_cfg.get("pitch", "-1Hz")
    volume = tts_cfg.get("volume", "+0%")

    print(f"[1/3] 准备合成语音（引擎: {provider}, 主播: {voice}, 语速: {rate}, 总字数: {script.char_count()} 字）...", flush=True)
    with tempfile.TemporaryDirectory(prefix="carplay_tts_") as tmp_dir_str:
        jobs = _collect_tts_jobs(script, Path(tmp_dir_str), config)
        print(f"      共 {len(jobs)} 个播音段落，正在并发合成...", flush=True)
        voice_files = await synthesize_batch(
            jobs=jobs,
            default_voice=voice,
            default_rate=rate,
            default_pitch=pitch,
            default_volume=volume,
            max_concurrency=3,
            provider=provider,
            tts_cfg=tts_cfg,
        )

        mp3_filename = f"{script.episode_id}.mp3"
        out_mp3 = EPISODES_DIR / mp3_filename
        print("[2/3] 正在进行车载广播母带混音（片头压低铺底 + 车载人声EQ + 响度标准化 -16 LUFS + ID3章节）...", flush=True)
        mix_cfg = {**config, "tts": {**config["tts"], "voice": voice}}
        final_path, dur_s, chapters = mix_episode(
            script=script,
            voice_files=voice_files,
            sound_assets=sounds,
            cover_art_path=cover_path,
            out_mp3_path=out_mp3,
            config=mix_cfg,
        )

    meta_path = EPISODES_DIR / f"{script.episode_id}.meta.json"
    save_episode_metadata(
        meta_path=meta_path,
        episode_id=script.episode_id,
        show_type=script.show_type,
        title=script.title,
        date_str=script.date_str,
        description=script.description,
        mp3_filename=mp3_filename,
        duration_seconds=dur_s,
        file_size_bytes=final_path.stat().st_size,
        chapters=[{"title": c.title, "start_ms": c.start_ms, "end_ms": c.end_ms} for c in chapters],
        voice_used=voice,
    )

    pruned = prune_old_episodes(int(config.get("audio", {}).get("retention_max_episodes", 30)))
    if pruned:
        print(f"      已自动清理 {pruned} 期较早节目以保持仓库精简。", flush=True)
    print("[3/3] 正在刷新播客订阅源 feed.xml 与试听页 index.html ...", flush=True)
    rebuild_feed_and_preview(config)
    print(f"[DONE] 节目已生成：{final_path}（时长 {int(dur_s//60)}分{int(dur_s%60):02d}秒，共 {len(chapters)} 个 CarPlay 章节）", flush=True)
    return final_path, dur_s


async def generate_voice_samples(config: dict[str, Any]) -> list[dict[str, Any]]:
    """生成三位候选主播的 25 秒广播风音色试听对比片段。"""
    sounds, _ = _ensure_assets(config)
    st_name = config["station"]["name"]
    sample_text = (
        f"各位听众朋友，大家好，欢迎收听{st_name}。十一月不知不觉就走到最后一天了，外头天气挺凉，握方向盘前别忘了先开一下暖风。"
        "今天清晨五点二十一分，咱们迎来一个特别提气的好消息：神舟二十三号返回舱在东风着陆场稳稳落地，中国空间站第一次迎来了外籍航天员一同凯旋。"
        "来，系好安全带，咱们一边开车，一边聊聊今天国内、国际和科技圈最值得关注的事。"
    )
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="carplay_vsample_") as tmp_str:
        tmp_dir = Path(tmp_str)
        for item in AUDITION_VOICES:
            raw_mp3 = tmp_dir / f"{item['id']}.mp3"
            await synthesize_segment(
                text=sample_text,
                out_mp3=raw_mp3,
                voice=item["voice"],
                rate=item["rate"],
                pitch=item["pitch"],
            )
            out_file = SAMPLES_DIR / f"sample_{item['id']}.mp3"
            mix_voice_sample(
                voice_mp3=raw_mp3,
                intro_wav_path=sounds["intro"],
                out_mp3=out_file,
                enable_car_eq=bool(config["audio"].get("enable_car_eq", True)),
                voice_name=item["voice"],
            )
            manifest.append({
                "id": item["id"],
                "label": item["label"],
                "voice": item["voice"],
                "desc": item["desc"],
                "filename": out_file.name,
            })
            print(f"[OK] 生成音色试听样片：{out_file}")

    (SAMPLES_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rebuild_feed_and_preview(config)
    return manifest


def prune_old_episodes(max_keep: int = 30) -> int:
    """滚动保留最新 max_keep 期节目，自动清理更早的 MP3 与元数据，防止仓库体积膨胀。"""
    episodes = load_all_episodes(EPISODES_DIR)
    if len(episodes) <= max_keep:
        return 0
    removed = 0
    for old_ep in episodes[max_keep:]:
        mp3_f = EPISODES_DIR / old_ep["mp3_filename"]
        meta_f = EPISODES_DIR / f"{old_ep['episode_id']}.meta.json"
        for f in (mp3_f, meta_f):
            if f.exists():
                f.unlink()
        removed += 1
    return removed


def rebuild_feed_and_preview(config: dict[str, Any], base_url_override: str | None = None) -> tuple[Path, Path]:
    env_url = os.getenv("RADIO_BASE_URL", "").strip()
    effective_url = base_url_override or (env_url if env_url else None)
    episodes = load_all_episodes(EPISODES_DIR)
    samples_manifest_path = SAMPLES_DIR / "manifest.json"
    voice_samples = (
        json.loads(samples_manifest_path.read_text(encoding="utf-8"))
        if samples_manifest_path.exists()
        else []
    )
    feed_path = build_rss_feed(OUTPUT_DIR, episodes, config, base_url_override=effective_url)
    html_path = build_preview_html(
        OUTPUT_DIR, episodes, voice_samples, config, base_url_override=effective_url
    )
    return feed_path, html_path


def _local_lan_ip() -> str:
    """优先获取真实局域网 IPv4（避开 198.18.x.x 等代理虚拟网卡地址）。"""
    try:
        candidates = socket.gethostbyname_ex(socket.gethostname())[2]
        for prefix in ("192.168.", "10.", "172."):
            for ip in candidates:
                if ip.startswith(prefix):
                    return ip
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def _build_range_handler(directory: Path):
    """支持 HTTP Range (206 Partial Content) 的静态文件服务，确保浏览器与 iOS Safari 音频拖动/章节跳转瞬时生效。"""
    import mimetypes
    import os
    import re
    from urllib.parse import unquote

    class RangeHTTPRequestHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def end_headers(self):
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-cache")
            super().end_headers()

        def _send_file_range(self, head_only: bool = False):
            path_str = self.translate_path(self.path.split("?", 1)[0])
            path = Path(path_str)
            if path.is_dir():
                for idx_name in ("index.html", "index.htm"):
                    idx_path = path / idx_name
                    if idx_path.exists():
                        path = idx_path
                        break
                else:
                    return super().do_GET() if not head_only else super().do_HEAD()

            if not path.exists() or not path.is_file():
                self.send_error(404, "File not found")
                return

            file_size = path.stat().st_size
            ctype, _ = mimetypes.guess_type(str(path))
            if not ctype:
                if path.suffix.lower() == ".mp3":
                    ctype = "audio/mpeg"
                elif path.suffix.lower() == ".xml":
                    ctype = "application/rss+xml; charset=utf-8"
                else:
                    ctype = "application/octet-stream"

            range_hdr = self.headers.get("Range")
            start, end = 0, file_size - 1
            status = 200

            if range_hdr:
                m = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip())
                if m:
                    s_str, e_str = m.group(1), m.group(2)
                    if s_str:
                        start = int(s_str)
                        end = int(e_str) if e_str else file_size - 1
                    elif e_str:
                        suffix_len = int(e_str)
                        start = max(0, file_size - suffix_len)
                        end = file_size - 1
                    if start >= file_size or start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.end_headers()
                        return
                    end = min(end, file_size - 1)
                    status = 206

            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.end_headers()

            if head_only:
                return

            try:
                with path.open("rb") as fp:
                    fp.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fp.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def do_GET(self):
            self._send_file_range(head_only=False)

        def do_HEAD(self):
            self._send_file_range(head_only=True)

        def log_message(self, format, *args):
            pass

    return RangeHTTPRequestHandler


def cmd_serve(port: int, config: dict[str, Any]) -> None:
    lan_ip = _local_lan_ip()
    rebuild_feed_and_preview(config, base_url_override=f"http://{lan_ip}:{port}")

    handler_cls = _build_range_handler(OUTPUT_DIR)
    server = ThreadingHTTPServer(("0.0.0.0", port), handler_cls)
    print(f"本地试听页面：http://127.0.0.1:{port}/", flush=True)
    print(f"同 Wi-Fi 下 iPhone Safari 打开试听：http://{lan_ip}:{port}/", flush=True)
    print(f"局域网 RSS 地址：http://{lan_ip}:{port}/feed.xml", flush=True)
    print("按 Ctrl+C 停止服务。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")


def main() -> None:
    parser = argparse.ArgumentParser(description="行途新闻广播 - 私人 CarPlay 新闻电台生成器")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("fetch", help="抓取今日实时新闻并归档")

    p_gen = sub.add_parser("generate", help="抓新闻 -> 编排脚本 -> 合成一期完整电台")
    p_gen.add_argument("--type", choices=["daily", "weekly", "special"], default="daily")
    p_gen.add_argument("--topic", default=None, help="专题报道主题（仅 special 模式）")
    p_gen.add_argument("--voice", default=None, help="临时指定播音员语音 ID")
    p_gen.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD")
    p_gen.add_argument("--base-url", default=None, help="覆盖 RSS 托管基础 URL")
    p_gen.add_argument("--skip-if-exists", action="store_true", help="若当日同类型节目已存在则直接跳过（用于多重定时兜底防重）")

    p_ren = sub.add_parser("render-script", help="直接渲染指定 JSON 播音稿为完整电台 MP3")
    p_ren.add_argument("--script", required=True, help="JSON 播音稿路径")
    p_ren.add_argument("--voice", default=None, help="临时指定播音员语音 ID")
    p_ren.add_argument("--rebuild-sounds", action="store_true", help="重新合成广播音效素材")
    p_ren.add_argument("--base-url", default=None, help="覆盖 RSS 托管基础 URL")

    sub.add_parser("voice-samples", help="生成精选女主播的 30 秒电台音色对比小样")
    p_feed = sub.add_parser("build-feed", help="重新生成 feed.xml 和本地试听页")
    p_feed.add_argument("--base-url", default=None, help="覆盖 RSS 托管基础 URL")

    p_srv = sub.add_parser("serve", help="启动本地与局域网试听服务器")
    p_srv.add_argument("--port", type=int, default=8765)

    args = parser.parse_args()
    config = load_config()

    if args.command == "fetch":
        grouped, logs = asyncio.run(fetch_all_news(config["feeds"]))
        for line in logs:
            print(line)
        p = save_archive(grouped, ARCHIVE_DIR)
        print(f"新闻已归档：{p}")
    elif args.command == "generate":
        if args.base_url:
            os.environ["RADIO_BASE_URL"] = args.base_url
        date_str = args.date or datetime.now().strftime("%Y-%m-%d")
        target_mp3 = EPISODES_DIR / f"{date_str}_{args.type}.mp3"
        if args.skip_if_exists and target_mp3.exists() and target_mp3.stat().st_size > 10000:
            print(f"[SKIP] 当日节目已存在 ({target_mp3.name})，跳过重复生成。", flush=True)
            return
        use_llm = bool(config.get("llm", {}).get("enabled")) and bool(
            os.getenv(config.get("llm", {}).get("api_key_env", "RADIO_LLM_API_KEY"), "").strip()
        )
        if args.type == "daily":
            grouped, logs = asyncio.run(fetch_all_news(config["feeds"], enrich_full_text=True))
            for line in logs:
                print(line, flush=True)
            save_archive(grouped, ARCHIVE_DIR, date_str=date_str)
            if use_llm:
                raw_dict = {
                    cat: [
                        {
                            "title": it.title,
                            "summary": it.summary,
                            "source": it.source,
                            "body_paragraphs": it.body_paragraphs,
                        }
                        for it in items
                    ]
                    for cat, items in grouped.items()
                }
                script = generate_script_with_llm(raw_dict, config, show_type="daily", date_str=date_str)
            else:
                script = build_local_daily_script(grouped, config, date_str=date_str)
        else:
            # 周评与热点专题前先补抓一次当日最新新闻，确保归档库最新
            grouped_today, logs = asyncio.run(fetch_all_news(config["feeds"], enrich_full_text=True))
            for line in logs:
                print(line, flush=True)
            save_archive(grouped_today, ARCHIVE_DIR, date_str=date_str)
            lookback = int(config["shows"]["weekly"].get("lookback_days", 7))
            archive_data = load_recent_archives(ARCHIVE_DIR, days=lookback)
            if use_llm:
                script = generate_script_with_llm(
                    archive_data, config, show_type=args.type, date_str=date_str, topic=args.topic
                )
            elif args.type == "weekly":
                script = build_local_weekly_script(archive_data, config, date_str=date_str)
            else:
                recent_specials = [
                    ep.get("title", "")
                    for ep in load_all_episodes(EPISODES_DIR)
                    if ep.get("show_type") == "special"
                ][:8]
                script = build_local_special_script(
                    archive_data,
                    config,
                    date_str=date_str,
                    topic=args.topic,
                    recent_special_titles=recent_specials,
                )
        script_path = SCRIPTS_DIR / f"{script.episode_id}.json"
        script.save(script_path)
        print(f"播音稿已保存：{script_path}", flush=True)
        asyncio.run(render_script_to_episode(script, config, voice_override=args.voice))
    elif args.command == "render-script":
        if args.base_url:
            os.environ["RADIO_BASE_URL"] = args.base_url
        script = ShowScript.load(Path(args.script))
        asyncio.run(
            render_script_to_episode(
                script,
                config,
                voice_override=args.voice,
                force_sounds=args.rebuild_sounds,
            )
        )
    elif args.command == "voice-samples":
        asyncio.run(generate_voice_samples(config))
    elif args.command == "build-feed":
        feed_p, html_p = rebuild_feed_and_preview(config, base_url_override=args.base_url)
        print(f"已更新：{feed_p} 和 {html_p}")
    elif args.command == "serve":
        cmd_serve(args.port, config)


if __name__ == "__main__":
    main()
