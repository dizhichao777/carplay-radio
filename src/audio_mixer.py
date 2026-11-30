"""车载广播级母带混音与 ID3 章节封装引擎（CarPlay / 丰田荣放车厢声学专调）。

核心处理管线：
1. 人声车载 EQ + 动态压缩（滤除车厢低频共振、增强 3.2kHz 人声穿透力，高速行驶路噪下依然清晰）
2. 演播室级片头 Ducking 混音（主播开口播报呼号时，片头铺底音乐平滑压低 -16dB 并柔和淡出）
3. 板块转场片花 + 新闻条目轻提示音 + 结尾音乐渐入托底
4. EBU R128 广播标准响度标准化（-16 LUFS, True Peak -1.5 dBTP）
5. 写入标准 ID3v2.3 标签、1500x1500 电台封面与精确毫秒级 MP3 章节（CHAP/CTOC）
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import wave

import imageio_ffmpeg
from mutagen.id3 import (
    ID3,
    APIC,
    CHAP,
    COMM,
    CTOC,
    CTOCFlags,
    TALB,
    TCON,
    TDRC,
    TIT2,
    TPE1,
)
import numpy as np

from .script_writer import ShowScript


SAMPLE_RATE = 44100


@dataclass
class ChapterMark:
    title: str
    start_ms: int
    end_ms: int = 0


def _ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run_ffmpeg(args: list[str]) -> None:
    cmd = [_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 执行失败:\n{proc.stderr}")


def _load_wav_float(path: Path) -> np.ndarray:
    """读取 16-bit WAV 为 float64 立体声数组，范围 [-1.0, 1.0]。"""
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sr != SAMPLE_RATE:
        raise ValueError(f"WAV 采样率 {sr} 与目标 {SAMPLE_RATE} 不一致: {path}")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if ch == 1:
        data = np.stack([data, data], axis=1)
    else:
        data = data.reshape(-1, ch)[:, :2]
    return data


def _save_wav_float(stereo: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.999, 0.999)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def _decode_voice_with_car_eq(
    mp3_path: Path,
    wav_out: Path,
    enable_car_eq: bool = True,
    warm_mic_profile: bool = True,
    voice_gender: str = "auto",
) -> np.ndarray:
    """将单段 TTS MP3 解码为 44.1kHz 立体声 WAV，并施加温暖演播室话筒母带链（自动区分男女声频段）。"""
    if enable_car_eq and warm_mic_profile and voice_gender == "female":
        # 女主播温暖广播话筒链（针对女声基频与齿音频段专调）：
        # 1) highpass 90Hz 切掉车厢低频轰鸣
        # 2) 230Hz +2.4dB 增强女声温润胸腔厚度（经典电台女主播贴近话筒的柔和磁性）
        # 3) 520Hz -1.0dB 清理轻微盒感
        # 4) 2800Hz +0.9dB 柔和穿透荣放高速路噪，绝不尖刺
        # 5) 6800Hz -2.4dB 强效柔化女声齿音（消除 AI 女声 s/sh/x 的冰冷塑料感）
        # 6) 顺滑广播级压缩，语调温柔连贯
        af = (
            "highpass=f=90,"
            "equalizer=f=230:t=q:w=1.1:g=2.4,"
            "equalizer=f=520:t=q:w=1.2:g=-1.0,"
            "equalizer=f=2800:t=q:w=1.2:g=0.9,"
            "equalizer=f=6800:t=q:w=1.4:g=-2.4,"
            "acompressor=threshold=-20dB:ratio=2.4:attack=14:release=170:makeup=2.0,"
            "alimiter=limit=0.92"
        )
    elif enable_car_eq and warm_mic_profile:
        # 男主播温暖演播室电台话筒母带链（模拟 Shure SM7B / Electro-Voice RE20）：
        af = (
            "highpass=f=65,"
            "equalizer=f=150:t=q:w=1.1:g=2.2,"
            "equalizer=f=420:t=q:w=1.2:g=-1.2,"
            "equalizer=f=2700:t=q:w=1.2:g=1.2,"
            "equalizer=f=6200:t=q:w=1.4:g=-1.8,"
            "acompressor=threshold=-20dB:ratio=2.6:attack=12:release=160:makeup=2.2,"
            "alimiter=limit=0.92"
        )
    elif enable_car_eq:
        af = (
            "highpass=f=85,"
            "equalizer=f=260:t=q:w=1.2:g=-1.8,"
            "equalizer=f=3200:t=q:w=1.1:g=2.2,"
            "equalizer=f=7500:t=q:w=1.5:g=0.8,"
            "acompressor=threshold=-20dB:ratio=3.0:attack=8:release=120:makeup=2.5,"
            "alimiter=limit=0.92"
        )
    else:
        af = "alimiter=limit=0.95"

    _run_ffmpeg([
        "-i", str(mp3_path),
        "-ac", "2",
        "-ar", str(SAMPLE_RATE),
        "-af", af,
        "-sample_fmt", "s16",
        str(wav_out),
    ])
    arr = _load_wav_float(wav_out)
    return _trim_digital_silence(arr)


def infer_voice_gender(voice_name: str) -> str:
    """根据语音 ID 自动判断使用女声还是男声温暖话筒曲线。"""
    low = (voice_name or "").lower()
    female_markers = (
        "xiaoxiao", "xiaoyi", "xiaobei", "xiaoni", "hsiaochen", "hsiaoyu",
        "hiugaai", "hiumaan", "female", "ava", "emma", "vivienne", "xiaochun",
    )
    return "female" if any(m in low for m in female_markers) else "male"


def _generate_warm_room_tone(n_samples: int, level_db: float = -56.0) -> np.ndarray:
    """生成极微弱的温暖广播演播室空气底色（低通粉红噪声），消除句间‘真空断电’的机械冷感。"""
    rng = np.random.default_rng(20261130)
    white = rng.standard_normal((n_samples, 2))
    # 用快速一阶/二阶低通滤波塑造极温和的低频空气感，避免任何高频嘶声
    # 向量化滑动平均近似极柔低通，速度极快
    kernel_size = 24
    kernel = np.ones(kernel_size, dtype=np.float64) / kernel_size
    warm = np.empty_like(white)
    for ch in (0, 1):
        warm[:, ch] = np.convolve(white[:, ch], kernel, mode="same")
    rms = float(np.sqrt(np.mean(warm ** 2))) + 1e-12
    target_rms = 10.0 ** (level_db / 20.0)
    return warm * (target_rms / rms)


def _trim_digital_silence(stereo: np.ndarray, threshold: float = 0.004, pad_ms: int = 45) -> np.ndarray:
    """安全裁切 TTS 首尾多余静音，保留 45ms 自然呼吸边距，绝不吃字。"""
    if stereo.shape[0] == 0:
        return stereo
    amp = np.max(np.abs(stereo), axis=1)
    active = np.where(amp > threshold)[0]
    if active.size == 0:
        return stereo
    pad = int(pad_ms * SAMPLE_RATE / 1000)
    start = max(0, int(active[0]) - pad)
    end = min(stereo.shape[0], int(active[-1]) + pad)
    trimmed = stereo[start:end].copy()
    # 10ms 极短防爆音淡入淡出
    f = min(int(0.01 * SAMPLE_RATE), trimmed.shape[0] // 4)
    if f > 0:
        trimmed[:f] *= np.linspace(0.0, 1.0, f)[:, None]
        trimmed[-f:] *= np.linspace(1.0, 0.0, f)[:, None]
    return trimmed


def _silence(ms: int) -> np.ndarray:
    return np.zeros((max(1, int(ms * SAMPLE_RATE / 1000)), 2), dtype=np.float64)


def _overlay_at(base: np.ndarray, overlay: np.ndarray, offset_samples: int) -> np.ndarray:
    """将 overlay 叠加在 base 的 offset_samples 位置，必要时自动延长画布。"""
    end = offset_samples + overlay.shape[0]
    if end > base.shape[0]:
        out = np.zeros((end, 2), dtype=np.float64)
        out[:base.shape[0]] = base
    else:
        out = base.copy()
    out[offset_samples:end] += overlay
    return out


def _apply_ducking(
    music: np.ndarray,
    duck_start_s: float,
    duck_db: float = -16.0,
    ramp_s: float = 0.45,
) -> np.ndarray:
    """在 duck_start_s 处平滑将铺底音乐压低至 duck_db，并在末尾自然淡出。"""
    out = music.copy()
    n = out.shape[0]
    env = np.ones(n, dtype=np.float64)
    low_gain = 10.0 ** (duck_db / 20.0)

    s0 = max(0, int((duck_start_s - ramp_s) * SAMPLE_RATE))
    s1 = min(n, int(duck_start_s * SAMPLE_RATE))
    if s1 > s0:
        env[s0:s1] = np.linspace(1.0, low_gain, s1 - s0)
    if s1 < n:
        env[s1:] = low_gain

    # 最后 2.0 秒温柔淡出至零
    fade_n = min(n - s1, int(2.0 * SAMPLE_RATE))
    if fade_n > 0:
        env[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    return out * env[:, None]


def mix_episode(
    script: ShowScript,
    voice_files: dict[str, Path],
    sound_assets: dict[str, Path],
    cover_art_path: Path,
    out_mp3_path: Path,
    config: dict[str, Any],
) -> tuple[Path, float, list[ChapterMark]]:
    """合成完整一期广播节目 MP3，并返回 (输出路径, 总时长秒数, 章节列表)。"""
    audio_cfg = config.get("audio", {})
    enable_car_eq = bool(audio_cfg.get("enable_car_eq", True))
    warm_mic_profile = bool(audio_cfg.get("warm_mic_profile", True))
    enable_room_tone = bool(audio_cfg.get("enable_room_tone", True))
    enable_jingles = bool(audio_cfg.get("enable_jingles", True))
    duck_db = float(audio_cfg.get("intro_bed_duck_db", -18.0))
    item_pause_ms = int(audio_cfg.get("item_pause_ms", 420))
    section_pause_ms = int(audio_cfg.get("section_pause_ms", 650))
    para_pause_ms = int(audio_cfg.get("paragraph_pause_ms", 300))
    target_lufs = float(audio_cfg.get("target_lufs", -16.0))
    true_peak = float(audio_cfg.get("true_peak", -1.5))
    bitrate = str(audio_cfg.get("bitrate", "192k"))

    voice_gender = infer_voice_gender(str(config.get("tts", {}).get("voice", "")))
    with tempfile.TemporaryDirectory(prefix="carplay_mix_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)

        # 并行解码全部人声片段并施加温暖演播室话筒母带链
        decoded: dict[str, np.ndarray] = {}

        def _decode_one(pair: tuple[str, Path]) -> tuple[str, np.ndarray]:
            sid, mp3_p = pair
            wav_p = tmp_dir / f"{sid}.wav"
            return sid, _decode_voice_with_car_eq(
                mp3_p,
                wav_p,
                enable_car_eq=enable_car_eq,
                warm_mic_profile=warm_mic_profile,
                voice_gender=voice_gender,
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            for sid, arr in pool.map(_decode_one, list(voice_files.items())):
                decoded[sid] = arr

        intro_wav = _load_wav_float(sound_assets["intro"]) * 0.72 if enable_jingles else None
        section_wav = _load_wav_float(sound_assets["section"]) * 0.65 if enable_jingles else None
        item_wav = _load_wav_float(sound_assets["item"]) * 0.55 if enable_jingles else None
        outro_wav = _load_wav_float(sound_assets["outro"]) * 0.68 if enable_jingles else None

        chunks: list[np.ndarray] = []
        cursor_samples = 0
        chapters: list[ChapterMark] = []

        def _append(arr: np.ndarray) -> None:
            nonlocal cursor_samples
            chunks.append(arr)
            cursor_samples += arr.shape[0]

        def _cur_ms() -> int:
            return int(round(cursor_samples * 1000.0 / SAMPLE_RATE))

        # 1. 片头 + 开场白 Ducking 混音
        chapters.append(ChapterMark(title="开场与今日提要", start_ms=0))
        opening_voice = decoded["opening"]
        if intro_wav is not None:
            duck_at_s = 5.10
            ducked_intro = _apply_ducking(intro_wav, duck_start_s=duck_at_s, duck_db=duck_db)
            opening_block = _overlay_at(ducked_intro, opening_voice, int(duck_at_s * SAMPLE_RATE))
            _append(opening_block)
        else:
            _append(opening_voice)

        _append(_silence(350))

        # 2. 今日提要
        for idx in range(len(script.headlines_preview)):
            key = f"headline_{idx}"
            if key in decoded:
                _append(decoded[key])
                _append(_silence(260))

        # 3. 各大新闻板块与单条新闻
        for s_idx, sec in enumerate(script.sections):
            _append(_silence(section_pause_ms))
            if section_wav is not None:
                _append(section_wav)
                _append(_silence(260))

            sec_intro_key = f"sec_{s_idx}_intro"
            if sec_intro_key in decoded:
                _append(decoded[sec_intro_key])
                _append(_silence(360))

            for i_idx, item in enumerate(sec.items):
                if i_idx > 0:
                    _append(_silence(item_pause_ms))
                    if item_wav is not None:
                        _append(item_wav)
                        _append(_silence(260))

                chapters.append(
                    ChapterMark(
                        title=f"【{sec.title}】{item.chapter_title}",
                        start_ms=_cur_ms(),
                    )
                )
                for p_idx in range(len(item.paragraphs)):
                    p_key = f"sec_{s_idx}_item_{i_idx}_p_{p_idx}"
                    if p_key in decoded:
                        _append(decoded[p_key])
                        if p_idx < len(item.paragraphs) - 1:
                            _append(_silence(para_pause_ms))

        # 4. 结束语 + 收尾音乐渐入托底
        _append(_silence(section_pause_ms))
        closing_voice = decoded["closing"]
        if outro_wav is not None:
            # 结束语最后 2.4 秒时收尾音乐轻柔垫入，说完后自然渐强收束
            overlap_samples = min(closing_voice.shape[0], int(2.4 * SAMPLE_RATE))
            music_offset = max(0, closing_voice.shape[0] - overlap_samples)
            outro_block = _overlay_at(closing_voice, outro_wav, music_offset)
            _append(outro_block)
        else:
            _append(closing_voice)
            _append(_silence(800))

        # 拼接总母带 + 注入极微弱演播室空气底色（彻底消除句间死寂冰冷感）
        full_master = np.concatenate(chunks, axis=0)
        if enable_room_tone:
            room = _generate_warm_room_tone(full_master.shape[0], level_db=-56.0)
            # 片头前 0.1s 和末尾 0.5s 随节目淡入淡出
            f_out = min(int(0.8 * SAMPLE_RATE), room.shape[0])
            room[-f_out:] *= np.linspace(1.0, 0.0, f_out)[:, None]
            full_master = full_master + room
        # 柔和防削波
        full_master = np.tanh(full_master * 0.98) / np.tanh(0.98)
        total_ms = int(round(full_master.shape[0] * 1000.0 / SAMPLE_RATE))

        # 回填章节结束时间
        for idx, ch in enumerate(chapters):
            ch.end_ms = chapters[idx + 1].start_ms if idx + 1 < len(chapters) else total_ms

        raw_master_wav = tmp_dir / "master_raw.wav"
        _save_wav_float(full_master, raw_master_wav)

        # 5. EBU R128 响度标准化 + 高音质 MP3 编码（适合车载蓝牙/CarPlay）
        out_mp3_path.parent.mkdir(parents=True, exist_ok=True)
        _run_ffmpeg([
            "-i", str(raw_master_wav),
            "-af", f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=9",
            "-codec:a", "libmp3lame",
            "-b:a", bitrate,
            "-ar", str(SAMPLE_RATE),
            "-ac", "2",
            str(out_mp3_path),
        ])

    # 6. 写入 ID3v2.3 标签、封面与 MP3 章节标记（Apple Podcasts / Pocket Casts / Overcast 原生识别）
    _write_id3_tags(
        mp3_path=out_mp3_path,
        script=script,
        cover_art_path=cover_art_path,
        chapters=chapters,
        station_name=config["station"]["name"],
    )
    return out_mp3_path, total_ms / 1000.0, chapters


def _write_id3_tags(
    mp3_path: Path,
    script: ShowScript,
    cover_art_path: Path,
    chapters: list[ChapterMark],
    station_name: str,
) -> None:
    tags = ID3()
    tags.add(TIT2(encoding=3, text=script.title))
    tags.add(TPE1(encoding=3, text=station_name))
    tags.add(TALB(encoding=3, text=station_name))
    tags.add(TDRC(encoding=3, text=script.date_str))
    tags.add(TCON(encoding=3, text="Podcast"))
    tags.add(COMM(encoding=3, lang="zho", desc="", text=script.description))

    if cover_art_path.exists():
        mime = "image/png" if cover_art_path.suffix.lower() == ".png" else "image/jpeg"
        tags.add(
            APIC(
                encoding=3,
                mime=mime,
                type=3,
                desc="Cover",
                data=cover_art_path.read_bytes(),
            )
        )

    child_ids: list[str] = []
    for idx, ch in enumerate(chapters):
        cid = f"chp{idx:02d}"
        child_ids.append(cid)
        tags.add(
            CHAP(
                element_id=cid,
                start_time=ch.start_ms,
                end_time=max(ch.start_ms + 500, ch.end_ms),
                sub_frames=[TIT2(encoding=3, text=ch.title)],
            )
        )

    if child_ids:
        tags.add(
            CTOC(
                element_id="toc",
                flags=CTOCFlags.TOP_LEVEL | CTOCFlags.ORDERED,
                child_element_ids=child_ids,
                sub_frames=[TIT2(encoding=3, text="节目章节目录")],
            )
        )

    tags.save(str(mp3_path), v2_version=3)


def mix_voice_sample(
    voice_mp3: Path,
    intro_wav_path: Path,
    out_mp3: Path,
    enable_car_eq: bool = True,
    voice_name: str = "",
) -> Path:
    """将单个音色试听片段与短版新闻片头混音，用于直观对比不同主播的电台质感。"""
    gender = infer_voice_gender(voice_name)
    with tempfile.TemporaryDirectory(prefix="carplay_sample_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        voice = _decode_voice_with_car_eq(
            voice_mp3, tmp_dir / "v.wav", enable_car_eq=enable_car_eq, voice_gender=gender
        )
        intro = _load_wav_float(intro_wav_path) * 0.72
        ducked = _apply_ducking(intro, duck_start_s=5.10, duck_db=-17.0)
        mixed = _overlay_at(ducked, voice, int(5.10 * SAMPLE_RATE))
        mixed = np.concatenate([mixed, _silence(450)], axis=0)
        room = _generate_warm_room_tone(mixed.shape[0], level_db=-56.0)
        mixed = mixed + room
        raw_wav = tmp_dir / "sample.wav"
        _save_wav_float(mixed, raw_wav)
        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        _run_ffmpeg([
            "-i", str(raw_wav),
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=9",
            "-codec:a", "libmp3lame",
            "-b:a", "192k",
            "-ar", str(SAMPLE_RATE),
            "-ac", "2",
            str(out_mp3),
        ])
    return out_mp3
