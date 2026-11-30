"""广播电台音效合成引擎（纯代码零版权生成片头、板块片花、条目提示音与收尾音乐）。

设计理念：
- 面向车厢声学与经典新闻广播美学（参考中国之声 / BBC / NPR 现代新闻台质感）
- 采用多谐波电钢/马林巴 + 温暖合成铜管铺底 + 立体声早期反射混响，避免生硬蜂鸣
- 全部 44.1kHz 16-bit 立体声 WAV 输出，可直接供母带混音引擎调用
"""

from __future__ import annotations

from pathlib import Path
import wave
import numpy as np


SAMPLE_RATE = 44100


def _note_freq(note: str) -> float:
    """将音名（如 D4, F#5, Bb3）转换为频率（Hz）。"""
    semitones = {
        "C": -9, "C#": -8, "Db": -8,
        "D": -7, "D#": -6, "Eb": -6,
        "E": -5,
        "F": -4, "F#": -3, "Gb": -3,
        "G": -2, "G#": -1, "Ab": -1,
        "A": 0,  "A#": 1,  "Bb": 1,
        "B": 2,
    }
    if len(note) >= 3 and note[1] in ("#", "b"):
        pitch, octave = note[:2], int(note[2:])
    else:
        pitch, octave = note[0], int(note[1:])
    n = semitones[pitch] + (octave - 4) * 12
    return 440.0 * (2.0 ** (n / 12.0))


def _adsr(n_samples: int, sr: int, a: float, d: float, s_level: float, r: float) -> np.ndarray:
    """生成平滑 ADSR 包络。"""
    env = np.zeros(n_samples, dtype=np.float64)
    a_n = max(1, int(a * sr))
    d_n = max(1, int(d * sr))
    r_n = max(1, int(r * sr))
    s_n = max(0, n_samples - a_n - d_n - r_n)

    idx = 0
    end = min(n_samples, idx + a_n)
    if end > idx:
        env[idx:end] = np.linspace(0.0, 1.0, end - idx)
    idx = end

    end = min(n_samples, idx + d_n)
    if end > idx:
        env[idx:end] = np.linspace(1.0, s_level, end - idx)
    idx = end

    end = min(n_samples, idx + s_n)
    if end > idx:
        env[idx:end] = s_level
    idx = end

    if idx < n_samples:
        env[idx:] = np.linspace(env[idx - 1] if idx > 0 else s_level, 0.0, n_samples - idx)
    return env


def _synth_broadcast_bell(freq: float, dur: float, sr: int = SAMPLE_RATE, brightness: float = 0.6) -> np.ndarray:
    """合成清澈温润的现代新闻电台电钢/钟琴音色（FM + 泛音衰减）。"""
    n = int(dur * sr)
    t = np.arange(n, dtype=np.float64) / sr

    # FM 轻微泛音起振（前 80ms 略明亮，随后迅速变温润）
    mod_env = np.exp(-t * 9.0) * brightness
    mod = np.sin(2.0 * np.pi * (freq * 2.0) * t) * mod_env * 0.9

    wave_sig = (
        0.65 * np.sin(2.0 * np.pi * freq * t + mod)
        + 0.22 * np.sin(2.0 * np.pi * freq * 2.0 * t) * np.exp(-t * 3.5)
        + 0.09 * np.sin(2.0 * np.pi * freq * 3.0 * t) * np.exp(-t * 6.5)
        + 0.04 * np.sin(2.0 * np.pi * freq * 4.0 * t) * np.exp(-t * 10.0)
    )
    attack = np.minimum(1.0, t / 0.008)
    decay = np.exp(-t * (2.6 / max(0.35, dur)))
    fade_out = np.ones_like(t)
    tail = min(n, int(0.06 * sr))
    if tail > 0:
        fade_out[-tail:] = np.linspace(1.0, 0.0, tail)
    return wave_sig * attack * decay * fade_out


def _synth_warm_pad(freqs: list[float], dur: float, sr: int = SAMPLE_RATE, a: float = 0.35, r: float = 0.8) -> np.ndarray:
    """合成沉稳的演播室温暖合成铜管/弦乐铺底和弦。"""
    n = int(dur * sr)
    t = np.arange(n, dtype=np.float64) / sr
    out = np.zeros(n, dtype=np.float64)
    for f in freqs:
        # 轻微失谐双声部带来模拟合成器宽度
        for detune in (-0.0025, 0.0, 0.0025):
            ff = f * (1.0 + detune)
            voice = (
                0.62 * np.sin(2.0 * np.pi * ff * t)
                + 0.24 * np.sin(2.0 * np.pi * ff * 2.0 * t)
                + 0.10 * np.sin(2.0 * np.pi * ff * 3.0 * t)
                + 0.04 * np.sin(2.0 * np.pi * ff * 4.0 * t)
            )
            out += voice
    out /= max(1, len(freqs) * 3)
    env = _adsr(n, sr, a=a, d=0.25, s_level=0.82, r=r)
    return out * env


def _synth_bass_note(freq: float, dur: float, sr: int = SAMPLE_RATE) -> np.ndarray:
    """合成扎实克制的低频广播贝斯。"""
    n = int(dur * sr)
    t = np.arange(n, dtype=np.float64) / sr
    sig = (
        0.72 * np.sin(2.0 * np.pi * freq * t)
        + 0.22 * np.sin(2.0 * np.pi * freq * 2.0 * t) * np.exp(-t * 2.0)
        + 0.06 * np.sin(2.0 * np.pi * freq * 3.0 * t) * np.exp(-t * 5.0)
    )
    env = _adsr(n, sr, a=0.02, d=0.18, s_level=0.72, r=min(0.25, dur * 0.35))
    return sig * env


def _synth_ticker_pulse(dur: float, bpm: float = 120.0, sr: int = SAMPLE_RATE) -> np.ndarray:
    """合成极克制的新闻演播室时钟脉冲感（低音量高频轻点）。"""
    n = int(dur * sr)
    out = np.zeros(n, dtype=np.float64)
    step_s = 60.0 / bpm / 2.0  # 八分音符脉冲
    step_n = int(step_s * sr)
    click_n = int(0.028 * sr)
    t_click = np.arange(click_n, dtype=np.float64) / sr
    tick_hi = np.sin(2.0 * np.pi * 2350.0 * t_click) * np.exp(-t_click * 140.0)
    tick_lo = np.sin(2.0 * np.pi * 1480.0 * t_click) * np.exp(-t_click * 160.0)

    pos = 0
    idx = 0
    while pos + click_n < n:
        gain = 0.09 if (idx % 2 == 0) else 0.045
        wave_piece = tick_hi if (idx % 2 == 0) else tick_lo
        out[pos:pos + click_n] += wave_piece * gain
        pos += step_n
        idx += 1
    return out


def _add_stereo(canvas: np.ndarray, mono: np.ndarray, start_s: float, gain: float = 1.0, pan: float = 0.0, sr: int = SAMPLE_RATE) -> None:
    """将单声道素材按时间、增益与声像（-1左 到 +1右）叠加到立体声画布。"""
    start = int(start_s * sr)
    if start >= canvas.shape[0]:
        return
    end = min(canvas.shape[0], start + len(mono))
    seg = mono[:end - start] * gain
    left_g = np.cos((pan + 1.0) * np.pi / 4.0)
    right_g = np.sin((pan + 1.0) * np.pi / 4.0)
    canvas[start:end, 0] += seg * left_g
    canvas[start:end, 1] += seg * right_g


def _add_stereo_reverb(stereo: np.ndarray, sr: int = SAMPLE_RATE, wet: float = 0.22) -> np.ndarray:
    """轻量级广播室立体声混响（多抽头梳状反射，增添空间质感）。"""
    out = stereo.copy()
    taps = [
        (0.029, 0.34, 0.24),
        (0.053, 0.24, 0.31),
        (0.089, 0.19, 0.16),
        (0.137, 0.13, 0.15),
        (0.193, 0.09, 0.08),
    ]
    n = stereo.shape[0]
    rev = np.zeros_like(stereo)
    for delay_s, gl, gr in taps:
        d = int(delay_s * sr)
        if d < n:
            # 交叉立体声扩散
            rev[d:, 0] += stereo[:n - d, 1] * gl
            rev[d:, 1] += stereo[:n - d, 0] * gr
    # 简单一阶低通让混响尾音更柔和不刺耳
    alpha = 0.25
    for ch in (0, 1):
        y = rev[:, ch]
        for i in range(1, len(y)):
            y[i] = y[i - 1] + alpha * (y[i] - y[i - 1])
    return out * (1.0 - wet * 0.35) + rev * wet


def _normalize_and_save_wav(stereo: np.ndarray, out_path: Path, peak_db: float = -3.0, sr: int = SAMPLE_RATE) -> Path:
    """柔和限幅、归一化峰值并保存为 16-bit 立体声 WAV。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 轻微软削波防爆音
    stereo = np.tanh(stereo * 1.05) / np.tanh(1.05)
    peak = float(np.max(np.abs(stereo))) if stereo.size else 1.0
    target_amp = 10.0 ** (peak_db / 20.0)
    if peak > 1e-6:
        stereo = stereo * (target_amp / peak)
    # 末尾极短淡出防止点击音
    fade = min(int(0.02 * sr), stereo.shape[0])
    if fade > 0:
        stereo[-fade:, :] *= np.linspace(1.0, 0.0, fade)[:, None]

    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return out_path


def build_intro_jingle(out_path: Path) -> Path:
    """生成约 11.5 秒经典新闻广播片头（含 1.5s 报时 + 3.8s 主旋律 + 6.2s 演播室铺底）。"""
    dur = 11.5
    canvas = np.zeros((int(dur * SAMPLE_RATE), 2), dtype=np.float64)

    # 1. 经典整点新闻报时三轻一重（0.15s, 0.65s, 1.15s -> 1.65s 落音）
    for i, t0 in enumerate((0.15, 0.65, 1.15)):
        n = int(0.11 * SAMPLE_RATE)
        t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
        pip = np.sin(2.0 * np.pi * 1046.5 * t) * np.minimum(1.0, t / 0.005) * np.exp(-t * 28.0)
        _add_stereo(canvas, pip, t0, gain=0.26, pan=(-0.15 + i * 0.15))

    # 第4声定音 + 和弦展开
    resolve_pip = _synth_broadcast_bell(_note_freq("D6"), 0.75, brightness=0.55)
    _add_stereo(canvas, resolve_pip, 1.65, gain=0.28, pan=0.0)

    # 2. 新闻广播主题旋律（1.65s - 5.3s）：沉稳大气的 D 大调进行
    melody = [
        ("D5", 1.65, 0.50, 0.45, -0.12),
        ("A4", 2.02, 0.42, 0.36, 0.12),
        ("B4", 2.38, 0.45, 0.40, -0.08),
        ("D5", 2.75, 0.50, 0.44, 0.08),
        ("E5", 3.12, 0.46, 0.44, -0.05),
        ("F#5", 3.50, 0.65, 0.48, 0.05),
        ("A5", 4.05, 1.45, 0.52, 0.0),
        ("D5", 4.05, 1.45, 0.34, -0.18),
        ("F#5", 4.05, 1.45, 0.30, 0.18),
    ]
    for note, start, d, g, pan in melody:
        tone = _synth_broadcast_bell(_note_freq(note), d, brightness=0.72)
        _add_stereo(canvas, tone, start, gain=g, pan=pan)

    # 低频贝斯支撑
    bass_line = [
        ("D2", 1.65, 1.10, 0.42),
        ("B1", 2.75, 0.75, 0.38),
        ("G1", 3.50, 0.55, 0.40),
        ("D2", 4.05, 2.20, 0.44),
    ]
    for note, start, d, g in bass_line:
        _add_stereo(canvas, _synth_bass_note(_note_freq(note), d), start, gain=g, pan=0.0)

    # 铜管/弦乐和弦烘托
    pad1 = _synth_warm_pad([_note_freq("D3"), _note_freq("A3"), _note_freq("F#4")], 2.4, a=0.25, r=0.55)
    _add_stereo(canvas, pad1, 1.65, gain=0.34, pan=-0.06)

    pad2 = _synth_warm_pad([_note_freq("D3"), _note_freq("A3"), _note_freq("E4"), _note_freq("F#4")], 3.2, a=0.22, r=1.1)
    _add_stereo(canvas, pad2, 4.02, gain=0.40, pan=0.06)

    # 3. 演播室轻微节奏铺底（5.2s - 11.4s，供开场播报时压低铺底用）
    bed_pad = _synth_warm_pad([_note_freq("D3"), _note_freq("A3"), _note_freq("E4")], 6.4, a=0.6, r=2.0)
    _add_stereo(canvas, bed_pad, 5.0, gain=0.24, pan=0.0)

    ticker = _synth_ticker_pulse(9.2, bpm=116.0)
    # 渐入渐出时钟脉冲
    t_env = np.ones_like(ticker)
    fade_in_n = int(0.4 * SAMPLE_RATE)
    fade_out_n = int(2.6 * SAMPLE_RATE)
    t_env[:fade_in_n] = np.linspace(0.0, 1.0, fade_in_n)
    t_env[-fade_out_n:] = np.linspace(1.0, 0.0, fade_out_n)
    _add_stereo(canvas, ticker * t_env, 1.65, gain=0.65, pan=0.22)

    canvas = _add_stereo_reverb(canvas, wet=0.24)
    return _normalize_and_save_wav(canvas, out_path, peak_db=-2.5)


def build_section_stinger(out_path: Path) -> Path:
    """生成约 2.4 秒的板块转场片花（清晰大气，标志板块切换）。"""
    dur = 2.45
    canvas = np.zeros((int(dur * SAMPLE_RATE), 2), dtype=np.float64)

    notes = [
        ("A4", 0.05, 0.45, 0.36, -0.25),
        ("D5", 0.23, 0.50, 0.42, -0.08),
        ("E5", 0.41, 0.55, 0.45, 0.10),
        ("A5", 0.62, 1.55, 0.52, 0.22),
        ("F#5", 0.62, 1.50, 0.32, -0.20),
    ]
    for note, start, d, g, pan in notes:
        _add_stereo(canvas, _synth_broadcast_bell(_note_freq(note), d, brightness=0.68), start, gain=g, pan=pan)

    pad = _synth_warm_pad([_note_freq("D3"), _note_freq("A3"), _note_freq("F#4")], 1.85, a=0.12, r=0.85)
    _add_stereo(canvas, pad, 0.50, gain=0.30, pan=0.0)
    _add_stereo(canvas, _synth_bass_note(_note_freq("D2"), 1.35), 0.60, gain=0.34, pan=0.0)

    canvas = _add_stereo_reverb(canvas, wet=0.25)
    return _normalize_and_save_wav(canvas, out_path, peak_db=-4.5)


def build_item_chime(out_path: Path) -> Path:
    """生成约 0.85 秒的同板块新闻分隔轻提示音（柔和克制，不打断听感）。"""
    dur = 0.85
    canvas = np.zeros((int(dur * SAMPLE_RATE), 2), dtype=np.float64)

    tone1 = _synth_broadcast_bell(_note_freq("D5"), 0.45, brightness=0.35)
    tone2 = _synth_broadcast_bell(_note_freq("A5"), 0.62, brightness=0.32)
    _add_stereo(canvas, tone1, 0.04, gain=0.32, pan=-0.16)
    _add_stereo(canvas, tone2, 0.19, gain=0.38, pan=0.16)

    canvas = _add_stereo_reverb(canvas, wet=0.22)
    return _normalize_and_save_wav(canvas, out_path, peak_db=-10.0)


def build_outro_jingle(out_path: Path) -> Path:
    """生成约 7.5 秒的结束收尾音乐（前 2.5s 柔和托底，随后渐强优雅落幕）。"""
    dur = 7.5
    canvas = np.zeros((int(dur * SAMPLE_RATE), 2), dtype=np.float64)

    bed = _synth_warm_pad([_note_freq("G3"), _note_freq("B3"), _note_freq("D4")], 3.1, a=0.7, r=0.8)
    _add_stereo(canvas, bed, 0.0, gain=0.24, pan=0.0)

    resolve_pad = _synth_warm_pad(
        [_note_freq("D3"), _note_freq("A3"), _note_freq("E4"), _note_freq("F#4")],
        4.6, a=0.45, r=2.2,
    )
    _add_stereo(canvas, resolve_pad, 2.75, gain=0.42, pan=0.0)

    notes = [
        ("A5", 2.70, 0.55, 0.36, 0.18),
        ("F#5", 3.15, 0.55, 0.38, -0.14),
        ("E5", 3.60, 0.55, 0.40, 0.10),
        ("D5", 4.10, 2.60, 0.48, 0.0),
        ("A4", 4.10, 2.50, 0.30, -0.20),
    ]
    for note, start, d, g, pan in notes:
        _add_stereo(canvas, _synth_broadcast_bell(_note_freq(note), d, brightness=0.52), start, gain=g, pan=pan)

    _add_stereo(canvas, _synth_bass_note(_note_freq("G1"), 1.6), 1.15, gain=0.28, pan=0.0)
    _add_stereo(canvas, _synth_bass_note(_note_freq("D2"), 3.0), 4.05, gain=0.40, pan=0.0)

    canvas = _add_stereo_reverb(canvas, wet=0.28)
    return _normalize_and_save_wav(canvas, out_path, peak_db=-3.5)


def ensure_sound_assets(assets_dir: Path, force: bool = False) -> dict[str, Path]:
    """确保全部广播音效素材已生成。"""
    assets_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "intro": assets_dir / "intro_jingle.wav",
        "section": assets_dir / "section_stinger.wav",
        "item": assets_dir / "item_chime.wav",
        "outro": assets_dir / "outro_jingle.wav",
    }
    builders = {
        "intro": build_intro_jingle,
        "section": build_section_stinger,
        "item": build_item_chime,
        "outro": build_outro_jingle,
    }
    for key, p in paths.items():
        if force or not p.exists():
            builders[key](p)
    return paths
