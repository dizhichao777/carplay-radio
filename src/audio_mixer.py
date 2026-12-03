"""车载广播级母带混音与 ID3 章节封装引擎（超低内存流式混音版 · 适用于 1GB/2GB 轻量云服务器）。

核心处理管线：
1. 逐段流式解码并施加温暖演播室话筒母带链（自动区分男女声频段，女声 230Hz 温润厚度 + 6800Hz 齿音柔化）
2. 逐块流式注入极微弱 -56dB 演播室空气底色并直接写入 WAV，彻底避免整期音频常驻内存（峰值内存 < 50MB，
   即便是 1 小时每周深度复盘也不会触发 Linux OOM Killed）
3. 片头 Ducking 混音 + 板块转场片花 + 新闻条目轻提示音 + 结尾音乐渐入托底
4. EBU R128 广播标准响度标准化（-16 LUFS, True Peak -1.5 dBTP）
5. 写入标准 ID3v2.3 标签、1500x1500 阳光封面与精确毫秒级 MP3 章节（CHAP/CTOC）
"""

from __future__ import annotations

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
    """读取 16-bit WAV 为 float32 立体声数组，范围 [-1.0, 1.0]（相比 float64 节省 50% 内存）。"""
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sr != SAMPLE_RATE:
        raise ValueError(f"WAV 采样率 {sr} 与目标 {SAMPLE_RATE} 不一致: {path}")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / np.float32(32768.0)
    if ch == 1:
        data = np.stack([data, data], axis=1)
    else:
        data = data.reshape(-1, ch)[:, :2]
    return data


def _save_wav_float(stereo: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.999, 0.999)
    pcm = (clipped * np.float32(32767.0)).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def infer_voice_gender(voice_name: str) -> str:
    """根据语音 ID 自动判断使用女声还是男声温暖话筒曲线。"""
    low = (voice_name or "").lower()
    female_markers = (
        "xiaoxiao", "xiaoyi", "xiaobei", "xiaoni", "hsiaochen", "hsiaoyu",
        "hiugaai", "hiumaan", "female", "ava", "emma", "vivienne", "xiaochun",
    )
    return "female" if any(m in low for m in female_markers) else "male"


def _decode_voice_with_car_eq(
    mp3_path: Path,
    wav_out: Path,
    enable_car_eq: bool = True,
    warm_mic_profile: bool = True,
    voice_gender: str = "auto",
) -> np.ndarray:
    """将单段 TTS MP3 解码为 44.1kHz 立体声 WAV，并施加温暖演播室话筒母带链。"""
    if enable_car_eq and warm_mic_profile and voice_gender == "female":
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
        "-threads", "2",
        "-i", str(mp3_path),
        "-ac", "2",
        "-ar", str(SAMPLE_RATE),
        "-af", af,
        "-sample_fmt", "s16",
        str(wav_out),
    ])
    arr = _load_wav_float(wav_out)
    wav_out.unlink(missing_ok=True)
    return _trim_digital_silence(arr)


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
    f = min(int(0.01 * SAMPLE_RATE), trimmed.shape[0] // 4)
    if f > 0:
        ramp_in = np.linspace(0.0, 1.0, f, dtype=np.float32)[:, None]
        ramp_out = np.linspace(1.0, 0.0, f, dtype=np.float32)[:, None]
        trimmed[:f] *= ramp_in
        trimmed[-f:] *= ramp_out
    return trimmed


def _silence(ms: int) -> np.ndarray:
    return np.zeros((max(1, int(ms * SAMPLE_RATE / 1000)), 2), dtype=np.float32)


def _overlay_at(base: np.ndarray, overlay: np.ndarray, offset_samples: int) -> np.ndarray:
    """将 overlay 叠加在 base 的 offset_samples 位置，必要时自动延长画布。"""
    end = offset_samples + overlay.shape[0]
    if end > base.shape[0]:
        out = np.zeros((end, 2), dtype=np.float32)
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
    env = np.ones(n, dtype=np.float32)
    low_gain = np.float32(10.0 ** (duck_db / 20.0))

    s0 = max(0, int((duck_start_s - ramp_s) * SAMPLE_RATE))
    s1 = min(n, int(duck_start_s * SAMPLE_RATE))
    if s1 > s0:
        env[s0:s1] = np.linspace(1.0, float(low_gain), s1 - s0, dtype=np.float32)
    if s1 < n:
        env[s1:] = low_gain

    fade_n = min(n - s1, int(2.0 * SAMPLE_RATE))
    if fade_n > 0:
        env[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)
    return out * env[:, None]


class _StreamingMasterWriter:
    """O(1) 常量内存流式母带写入器：边混音边注入微空气底色并落盘 WAV，永不爆内存。"""

    def __init__(self, out_wav: Path, enable_room_tone: bool = True, room_level_db: float = -56.0) -> None:
        self._wf = wave.open(str(out_wav), "wb")
        self._wf.setnchannels(2)
        self._wf.setsampwidth(2)
        self._wf.setframerate(SAMPLE_RATE)
        self.cursor_samples = 0
        self._enable_room_tone = enable_room_tone
        self._room_amp = np.float32(10.0 ** (room_level_db / 20.0))
        # 预生成 2 秒可无缝循环的温暖低通演播室空气底色样本（仅占 0.7MB 内存！）
        rng = np.random.default_rng(20261130)
        loop_len = SAMPLE_RATE * 2
        white = rng.standard_normal((loop_len, 2)).astype(np.float32)
        kernel = np.ones(24, dtype=np.float32) / np.float32(24.0)
        warm = np.empty_like(white)
        for ch in (0, 1):
            warm[:, ch] = np.convolve(white[:, ch], kernel, mode="same")
        rms = float(np.sqrt(np.mean(warm ** 2))) + 1e-12
        self._room_loop = (warm * (float(self._room_amp) / rms)).astype(np.float32)
        self._room_pos = 0

    @property
    def current_ms(self) -> int:
        return int(round(self.cursor_samples * 1000.0 / SAMPLE_RATE))

    def _next_room_chunk(self, n: int) -> np.ndarray:
        loop_len = self._room_loop.shape[0]
        idx = (np.arange(n, dtype=np.int64) + self._room_pos) % loop_len
        self._room_pos = int((self._room_pos + n) % loop_len)
        return self._room_loop[idx]

    def write(self, arr: np.ndarray, fade_room_out: bool = False) -> None:
        n = arr.shape[0]
        if n == 0:
            return
        chunk = arr.astype(np.float32, copy=True)
        if self._enable_room_tone:
            room = self._next_room_chunk(n)
            if fade_room_out:
                f_out = min(int(0.8 * SAMPLE_RATE), n)
                room = room.copy()
                room[-f_out:] *= np.linspace(1.0, 0.0, f_out, dtype=np.float32)[:, None]
            chunk += room
        # 柔和防削波并直接转 int16 写入磁盘
        chunk = np.tanh(chunk * np.float32(0.98)) / np.float32(np.tanh(0.98))
        pcm = (np.clip(chunk, -0.999, 0.999) * np.float32(32767.0)).astype(np.int16)
        self._wf.writeframes(pcm.tobytes())
        self.cursor_samples += n

    def write_silence(self, ms: int) -> None:
        self.write(_silence(ms))

    def close(self) -> None:
        self._wf.close()


def mix_episode(
    script: ShowScript,
    voice_files: dict[str, Path],
    sound_assets: dict[str, Path],
    cover_art_path: Path,
    out_mp3_path: Path,
    config: dict[str, Any],
) -> tuple[Path, float, list[ChapterMark]]:
    """流式合成完整一期广播节目 MP3（峰值内存 < 50MB），并返回 (输出路径, 总时长秒数, 章节列表)。"""
    audio_cfg = config.get("audio", {})
    enable_car_eq = bool(audio_cfg.get("enable_car_eq", True))
    warm_mic_profile = bool(audio_cfg.get("warm_mic_profile", True))
    enable_room_tone = bool(audio_cfg.get("enable_room_tone", True))
    enable_jingles = bool(audio_cfg.get("enable_jingles", True))
    duck_db = float(audio_cfg.get("intro_bed_duck_db", -18.0))
    item_pause_ms = int(audio_cfg.get("item_pause_ms", 460))
    section_pause_ms = int(audio_cfg.get("section_pause_ms", 700))
    para_pause_ms = int(audio_cfg.get("paragraph_pause_ms", 340))
    target_lufs = float(audio_cfg.get("target_lufs", -16.0))
    true_peak = float(audio_cfg.get("true_peak", -1.5))
    bitrate = str(audio_cfg.get("bitrate", "128k"))
    voice_gender = infer_voice_gender(str(config.get("tts", {}).get("voice", "")))

    with tempfile.TemporaryDirectory(prefix="carplay_mix_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)

        def _decode_one(seg_id: str) -> np.ndarray | None:
            mp3_p = voice_files.get(seg_id)
            if not mp3_p or not mp3_p.exists():
                return None
            return _decode_voice_with_car_eq(
                mp3_p,
                tmp_dir / f"{seg_id}.wav",
                enable_car_eq=enable_car_eq,
                warm_mic_profile=warm_mic_profile,
                voice_gender=voice_gender,
            )

        intro_wav = (_load_wav_float(sound_assets["intro"]) * np.float32(0.72)) if enable_jingles else None
        section_wav = (_load_wav_float(sound_assets["section"]) * np.float32(0.65)) if enable_jingles else None
        item_wav = (_load_wav_float(sound_assets["item"]) * np.float32(0.55)) if enable_jingles else None
        outro_wav = (_load_wav_float(sound_assets["outro"]) * np.float32(0.68)) if enable_jingles else None

        raw_master_wav = tmp_dir / "master_raw.wav"
        writer = _StreamingMasterWriter(raw_master_wav, enable_room_tone=enable_room_tone)
        chapters: list[ChapterMark] = []

        try:
            # 1. 片头 + 开场白 Ducking 混音
            chapters.append(ChapterMark(title="开场与今日提要", start_ms=0))
            opening_voice = _decode_one("opening")
            if opening_voice is not None:
                if intro_wav is not None:
                    duck_at_s = 5.10
                    ducked_intro = _apply_ducking(intro_wav, duck_start_s=duck_at_s, duck_db=duck_db)
                    opening_block = _overlay_at(ducked_intro, opening_voice, int(duck_at_s * SAMPLE_RATE))
                    writer.write(opening_block)
                else:
                    writer.write(opening_voice)
            intro_wav = None  # 及时释放片头内存

            writer.write_silence(350)

            # 2. 今日提要
            for idx in range(len(script.headlines_preview)):
                seg = _decode_one(f"headline_{idx}")
                if seg is not None:
                    writer.write(seg)
                    writer.write_silence(260)

            # 3. 各大新闻板块与单条新闻（逐段解码、流式落盘、即用即释）
            for s_idx, sec in enumerate(script.sections):
                writer.write_silence(section_pause_ms)
                if section_wav is not None:
                    writer.write(section_wav)
                    writer.write_silence(260)

                sec_intro = _decode_one(f"sec_{s_idx}_intro")
                if sec_intro is not None:
                    writer.write(sec_intro)
                    writer.write_silence(360)

                for i_idx, item in enumerate(sec.items):
                    if i_idx > 0:
                        writer.write_silence(item_pause_ms)
                        if item_wav is not None:
                            writer.write(item_wav)
                            writer.write_silence(260)

                    chapters.append(
                        ChapterMark(
                            title=f"【{sec.title}】{item.chapter_title}",
                            start_ms=writer.current_ms,
                        )
                    )
                    for p_idx in range(len(item.paragraphs)):
                        seg = _decode_one(f"sec_{s_idx}_item_{i_idx}_p_{p_idx}")
                        if seg is not None:
                            writer.write(seg)
                            if p_idx < len(item.paragraphs) - 1:
                                writer.write_silence(para_pause_ms)

            # 4. 结束语 + 收尾音乐渐入托底
            writer.write_silence(section_pause_ms)
            closing_voice = _decode_one("closing")
            if closing_voice is not None:
                if outro_wav is not None:
                    overlap_samples = min(closing_voice.shape[0], int(2.4 * SAMPLE_RATE))
                    music_offset = max(0, closing_voice.shape[0] - overlap_samples)
                    outro_block = _overlay_at(closing_voice, outro_wav, music_offset)
                    writer.write(outro_block, fade_room_out=True)
                else:
                    writer.write(closing_voice, fade_room_out=True)
                    writer.write_silence(800)

            total_ms = writer.current_ms
        finally:
            writer.close()

        # 回填章节结束时间
        for idx, ch in enumerate(chapters):
            ch.end_ms = chapters[idx + 1].start_ms if idx + 1 < len(chapters) else total_ms

        # 5. EBU R128 响度标准化 + 高音质 MP3 编码（限制线程避免低内存服务器内存峰值过高）
        out_mp3_path.parent.mkdir(parents=True, exist_ok=True)
        _run_ffmpeg([
            "-threads", "2",
            "-i", str(raw_master_wav),
            "-af", f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=9",
            "-codec:a", "libmp3lame",
            "-b:a", bitrate,
            "-ar", str(SAMPLE_RATE),
            "-ac", "2",
            str(out_mp3_path),
        ])

    # 6. 写入 ID3v2.3 标签、封面与 MP3 章节标记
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
        intro = _load_wav_float(intro_wav_path) * np.float32(0.72)
        ducked = _apply_ducking(intro, duck_start_s=5.10, duck_db=-17.0)
        mixed = _overlay_at(ducked, voice, int(5.10 * SAMPLE_RATE))
        raw_wav = tmp_dir / "sample.wav"
        w = _StreamingMasterWriter(raw_wav, enable_room_tone=True)
        try:
            w.write(mixed, fade_room_out=True)
            w.write_silence(450)
        finally:
            w.close()
        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        _run_ffmpeg([
            "-threads", "2",
            "-i", str(raw_wav),
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=9",
            "-codec:a", "libmp3lame",
            "-b:a", "128k",
            "-ar", str(SAMPLE_RATE),
            "-ac", "2",
            str(out_mp3),
        ])
    return out_mp3
