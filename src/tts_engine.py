"""多引擎广播语音合成模块。

支持零成本 Edge TTS 与主流高拟真“真人温度”语音大模型一键切换：
- edge        : Microsoft Edge 神经语音（免费免 Key，适合零成本验证）
- minimax     : MiniMax Speech-02/2.5 HD（中文情感呼吸感与电台温度极佳）
- volcengine  : 火山引擎豆包大模型语音（新闻广播/磁性电台男声极贴近真人）
- fish        : Fish Audio（支持海量真人广播音色与自定义音色克隆）
- openai_compat: 任意兼容 OpenAI /v1/audio/speech 的云端或本地 GPU 语音服务（如本地 CosyVoice2 / IndexTTS / GPT-4o-mini-tts）
"""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
import re
from typing import Any
import uuid

import edge_tts
import httpx


# 播音防错词典：将容易被 TTS 机械读错的英文缩写、比分或符号转换为自然播音读法
BROADCAST_REPLACEMENTS: list[tuple[str, str]] = [
    (r"(\d+)\s*:\s*(\d+)", r"\1比\2"),
    (r"\bUNESCO\b", "联合国教科文组织"),
    (r"\bAPEC\b", "亚太经合组织"),
    (r"\bCNPC\b", "中石油"),
    (r"\bMLCC\b", "多层陶瓷电容器"),
    (r"\bOPEC\+", "欧佩克加"),
    (r"\bGLM-5\.4\b", "GLM五点四"),
    (r"\bMiniCPM\b", "Mini CPM"),
    (r"\bBlackwell\b", "布莱克威尔"),
    (r"「|」|『|』|【|】", ""),
    (r"（[^）]{1,4}图）|\(图\)", ""),
    (r"\s+", " "),
]


def normalize_for_broadcast(text: str) -> str:
    """将文本清洗为适合中文专业新闻播音员朗读的自然表达。"""
    cleaned = text.strip()
    for pattern, repl in BROADCAST_REPLACEMENTS:
        cleaned = re.sub(pattern, repl, cleaned)
    return cleaned.strip()


async def _synth_edge(
    spoken: str,
    out_mp3: Path,
    voice: str,
    rate: str,
    pitch: str,
    volume: str,
) -> None:
    comm = edge_tts.Communicate(
        text=spoken,
        voice=voice,
        rate=rate,
        pitch=pitch,
        volume=volume,
    )
    await comm.save(str(out_mp3))


async def _synth_minimax(spoken: str, out_mp3: Path, tts_cfg: dict[str, Any], voice: str) -> None:
    """MiniMax Speech-02-HD / Speech-2.5-HD（高拟真温暖电台主播）。"""
    mm = tts_cfg.get("minimax", {})
    api_key = os.getenv(mm.get("api_key_env", "MINIMAX_API_KEY"), "").strip()
    group_id = os.getenv(mm.get("group_id_env", "MINIMAX_GROUP_ID"), "").strip()
    if not api_key:
        raise RuntimeError("请先设置环境变量 MINIMAX_API_KEY")

    endpoint = mm.get("api_base", "https://api.minimaxi.com/v1/t2a_v2")
    if group_id and "GroupId=" not in endpoint:
        endpoint = f"{endpoint}?GroupId={group_id}"

    payload = {
        "model": mm.get("model", "speech-02-hd"),
        "text": spoken,
        "stream": False,
        "voice_setting": {
            "voice_id": voice or mm.get("voice_id", "male-qn-jingying"),
            "speed": float(mm.get("speed", 1.0)),
            "vol": float(mm.get("vol", 1.0)),
            "pitch": int(mm.get("pitch", 0)),
        },
        "audio_setting": {
            "sample_rate": 44100,
            "bitrate": 128000,
            "format": "mp3",
            "channel": 1,
        },
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(endpoint, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    audio_hex = body.get("data", {}).get("audio", "")
    if not audio_hex:
        raise RuntimeError(f"MiniMax 语音返回异常: {body.get('base_resp', body)}")
    out_mp3.write_bytes(bytes.fromhex(audio_hex))


async def _synth_volcengine(spoken: str, out_mp3: Path, tts_cfg: dict[str, Any], voice: str) -> None:
    """火山引擎豆包大模型语音（BigTTS 新闻/磁性广播音色）。"""
    vc = tts_cfg.get("volcengine", {})
    app_id = os.getenv(vc.get("app_id_env", "VOLC_APP_ID"), "").strip()
    token = os.getenv(vc.get("token_env", "VOLC_ACCESS_TOKEN"), "").strip()
    if not app_id or not token:
        raise RuntimeError("请先设置环境变量 VOLC_APP_ID 和 VOLC_ACCESS_TOKEN")

    payload = {
        "app": {
            "appid": app_id,
            "token": token,
            "cluster": vc.get("cluster", "volcano_tts"),
        },
        "user": {"uid": "carplay_radio_host"},
        "audio": {
            "voice_type": voice or vc.get("voice_type", "zh_male_xinwen_mars_bigtts"),
            "encoding": "mp3",
            "speed_ratio": float(vc.get("speed_ratio", 1.0)),
            "volume_ratio": float(vc.get("volume_ratio", 1.0)),
            "pitch_ratio": float(vc.get("pitch_ratio", 1.0)),
        },
        "request": {
            "reqid": str(uuid.uuid4()),
            "text": spoken,
            "text_type": "plain",
            "operation": "query",
        },
    }
    headers = {"Authorization": f"Bearer;{token}", "Content-Type": "application/json"}
    endpoint = vc.get("endpoint", "https://openspeech.bytedance.com/api/v1/tts")
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(endpoint, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    if body.get("code") != 3000 or not body.get("data"):
        raise RuntimeError(f"火山引擎豆包语音返回异常: {body.get('message', body)}")
    out_mp3.write_bytes(base64.b64decode(body["data"]))


async def _synth_fish(spoken: str, out_mp3: Path, tts_cfg: dict[str, Any], voice: str) -> None:
    """Fish Audio 高拟真真人音色（支持社区主播或自定义克隆音色）。"""
    fc = tts_cfg.get("fish", {})
    api_key = os.getenv(fc.get("api_key_env", "FISH_API_KEY"), "").strip()
    if not api_key:
        raise RuntimeError("请先设置环境变量 FISH_API_KEY")

    payload: dict[str, Any] = {
        "text": spoken,
        "format": "mp3",
        "mp3_bitrate": 128,
        "normalize": True,
    }
    ref_id = voice or fc.get("reference_id", "")
    if ref_id:
        payload["reference_id"] = ref_id

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "model": fc.get("model", "s1"),
    }
    endpoint = fc.get("endpoint", "https://api.fish.audio/v1/tts")
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(endpoint, headers=headers, json=payload)
        resp.raise_for_status()
        out_mp3.write_bytes(resp.content)


async def _synth_openai_compat(spoken: str, out_mp3: Path, tts_cfg: dict[str, Any], voice: str) -> None:
    """兼容 OpenAI /v1/audio/speech 的任意云端或本地 GPU 语音服务（如本地 CosyVoice2 / IndexTTS / OpenAI TTS）。"""
    oc = tts_cfg.get("openai_compat", {})
    api_key = os.getenv(oc.get("api_key_env", "RADIO_TTS_API_KEY"), "local-key").strip()
    endpoint = oc.get("api_base", "http://127.0.0.1:8000/v1").rstrip("/") + "/audio/speech"
    payload: dict[str, Any] = {
        "model": oc.get("model", "gpt-4o-mini-tts"),
        "input": spoken,
        "voice": voice or oc.get("voice", "alloy"),
        "response_format": "mp3",
        "speed": float(oc.get("speed", 1.0)),
    }
    if oc.get("instructions"):
        payload["instructions"] = oc["instructions"]
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(endpoint, headers=headers, json=payload)
        resp.raise_for_status()
        out_mp3.write_bytes(resp.content)


async def synthesize_segment(
    text: str,
    out_mp3: Path,
    voice: str = "zh-CN-YunyangNeural",
    rate: str = "-1%",
    pitch: str = "-2Hz",
    volume: str = "+0%",
    retries: int = 4,
    provider: str = "edge",
    tts_cfg: dict[str, Any] | None = None,
) -> Path:
    """合成单段播音音频（自动路由多引擎 + 重试 + 播音文本标准化）。"""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    spoken = normalize_for_broadcast(text)
    if not spoken:
        raise ValueError("待合成的播音文本为空")
    tts_cfg = tts_cfg or {}

    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            if provider == "edge":
                await asyncio.wait_for(
                    _synth_edge(spoken, out_mp3, voice=voice, rate=rate, pitch=pitch, volume=volume),
                    timeout=45.0,
                )
            elif provider == "minimax":
                await _synth_minimax(spoken, out_mp3, tts_cfg, voice=voice)
            elif provider == "volcengine":
                await _synth_volcengine(spoken, out_mp3, tts_cfg, voice=voice)
            elif provider == "fish":
                await _synth_fish(spoken, out_mp3, tts_cfg, voice=voice)
            elif provider == "openai_compat":
                await _synth_openai_compat(spoken, out_mp3, tts_cfg, voice=voice)
            else:
                raise ValueError(f"不支持的 TTS 引擎: {provider}")

            if out_mp3.exists() and out_mp3.stat().st_size > 200:
                return out_mp3
        except Exception as exc:
            last_err = exc
            await asyncio.sleep(0.8 * attempt)

    raise RuntimeError(f"语音合成失败（引擎={provider}，已重试 {retries} 次）: {last_err}")


async def synthesize_batch(
    jobs: list[dict[str, Any]],
    default_voice: str,
    default_rate: str,
    default_pitch: str,
    default_volume: str = "+0%",
    max_concurrency: int = 3,
    provider: str = "edge",
    tts_cfg: dict[str, Any] | None = None,
) -> dict[str, Path]:
    """受控并发批量合成全部播音片段。"""
    sem = asyncio.Semaphore(max_concurrency)
    results: dict[str, Path] = {}

    async def _worker(job: dict[str, Any]) -> None:
        async with sem:
            out_path = await synthesize_segment(
                text=job["text"],
                out_mp3=job["out_path"],
                voice=job.get("voice", default_voice),
                rate=job.get("rate", default_rate),
                pitch=job.get("pitch", default_pitch),
                volume=job.get("volume", default_volume),
                provider=provider,
                tts_cfg=tts_cfg,
            )
            results[job["id"]] = out_path

    await asyncio.gather(*(_worker(j) for j in jobs))
    return results


# 供用户对比“哪种免费女声最有真人电台温度”的精选候选女主播（均配合女声专属 230Hz 温暖话筒母带）
AUDITION_VOICES = [
    {
        "id": "xiaoxiao_warm_news",
        "label": "晓晓·温润沉稳新闻女主播（免费首选推荐）",
        "voice": "zh-CN-XiaoxiaoNeural",
        "rate": "-2%",
        "pitch": "-3Hz",
        "desc": "压低3Hz并略放慢节奏，兼顾专业新闻播音腔与真人温润陪伴感",
    },
    {
        "id": "xiaoxiao_bright_fm",
        "label": "晓晓·亲切自然通勤女主播",
        "voice": "zh-CN-XiaoxiaoNeural",
        "rate": "-1%",
        "pitch": "+0Hz",
        "desc": "原声线更明亮清润，像早高峰交通广播的亲切老搭档",
    },
    {
        "id": "xiaoyi_traffic_fm",
        "label": "晓伊·都市交通广播活力女主播",
        "voice": "zh-CN-XiaoyiNeural",
        "rate": "-2%",
        "pitch": "-4Hz",
        "desc": "语气起伏更生动活泼，微降音调后自然松弛、少了朗读腔",
    },
    {
        "id": "hsiaoyu_elegant_fm",
        "label": "晓雨·大气温婉知性电台女声",
        "voice": "zh-TW-HsiaoYuNeural",
        "rate": "-1%",
        "pitch": "-2Hz",
        "desc": "温婉大气、咬字舒缓柔和，久听完全不刺耳",
    },
    {
        "id": "hsiaochen_soft_fm",
        "label": "晓臻·柔声调频陪伴女主播",
        "voice": "zh-TW-HsiaoChenNeural",
        "rate": "-2%",
        "pitch": "-1Hz",
        "desc": "经典 FM 晚间调频电台柔声质感，人情温度极高",
    },
]
