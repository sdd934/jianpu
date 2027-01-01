# -*- coding: utf-8 -*-
"""
简谱编辑器 App (Kivy) v0.2
=========================
功能:
  - 简谱文本编辑 (数字记谱法)
  - 速度 (BPM) 调整
  - 拍号选择 (2/4, 3/4, 4/4, 6/8)
  - 播放: 合成音频 + 节拍器 (强拍重音)
  - 播放时高亮当前小节 + 节拍指示灯

记谱规则:
  1-7   音符 do re mi fa sol la si (默认中音, 四分音符)
  +1    高音 (数字前加 +)
  -1    低音 (数字前加 -)
  0     休止符
  5-    延长一拍 (可叠加: 5--; 后接音符请加空格 "5- 5")
  5.    附点 (时值 x1.5)
  5_    八分音符 (半拍)   5__ 十六分音符 (1/4拍)
        (下划线减半拍, 可与附点组合: 5._ = 附点八分 = 0.75拍)
  |     小节线 (仅作显示分隔, 不影响时值)
  示例: 1 1 5 5 | 6_ 6_ 6_ 6_ 5_ 5_ 5_ 5_ | 4 4 3 3 | 2_ 2_ 1- |
"""

import os
import time
import wave
import tempfile
import threading
import numpy as np

from kivy.app import App
from kivy.clock import Clock
from kivy.graphics import Color, Rectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.slider import Slider
from kivy.uix.spinner import Spinner
from kivy.core.audio import SoundLoader

SR = 22050  # 采样率

# 唱名频率 (1=C, 中音 do = C4)
FREQS = {1: 261.63, 2: 293.66, 3: 329.63,
         4: 349.23, 5: 392.00, 6: 440.00, 7: 493.88}

SAMPLE_SONG = """1 1 5 5 | 6_ 6_ 6_ 6_ 5_ 5_ 5_ 5_ | 4 4 3 3 | 2 2 1- |
5 5 4 4 | 3 3 2- | 5_ 5_ 5_ 5_ 4_ 4_ 4_ 4_ | 3__ 3__ 3__ 3__ 3__ 3__ 3__ 3__ 2__ 2__ 2__ 2__ 2__ 2__ 2__ 2__ |
1 1 5 5 | 6 6 5- | 4 4 3 3 | 2 2 1- ||"""


def parse_jianpu(text):
    """解析简谱文本 -> [(唱名1-7或0休止, 八度-1/0/+1, 时值拍数), ...]"""
    notes = []
    octave = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '+':
            octave = 1
            i += 1
        elif ch == '-':
            # 连续 '-' 后紧跟数字 => 低音记号; 否则 => 延长上一音符
            j = i
            while j < n and text[j] == '-':
                j += 1
            if j < n and text[j].isdigit():
                octave = -1
                i = j
            else:
                if notes:
                    d, o, b = notes[-1]
                    notes[-1] = (d, o, b + (j - i))
                i = j
        elif ch.isdigit():
            degree = int(ch)
            beats = 1.0
            i += 1
            # 后缀: . 附点(x1.5)  _ 减半拍, 可混合出现
            while i < n and text[i] in '._':
                if text[i] == '.':
                    beats *= 1.5
                else:
                    beats /= 2.0
                i += 1
            notes.append((degree, octave, beats))
            octave = 0
        else:
            # 小节线、空格、换行等忽略
            i += 1
    return notes


def make_note(degree, octave, dur):
    """合成一个乐音: 基波+泛音, 简单包络"""
    f = FREQS.get(degree, 0.0)
    if octave > 0:
        f *= 2.0
    elif octave < 0:
        f /= 2.0
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    env = np.minimum(t / 0.015, 1.0) * np.exp(-t / max(dur * 0.9, 0.05))
    sig = (np.sin(2 * np.pi * f * t)
           + 0.35 * np.sin(4 * np.pi * f * t)
           + 0.15 * np.sin(6 * np.pi * f * t))
    return (sig * env).astype(np.float32)


def make_click(accent, dur=0.05):
    """节拍器咔哒声: 强拍低频重音, 弱拍高频短音"""
    f = 1500.0 if accent else 2200.0
    amp = 0.9 if accent else 0.55
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    env = np.exp(-t / 0.008)
    return (amp * np.sin(2 * np.pi * f * t) * env).astype(np.float32)


def render(notes, bpm, beats_per_bar, with_metronome=True):
    """渲染整首曲子为 16bit PCM numpy 数组"""
    beat = 60.0 / bpm
    total_beats = sum(b for _, _, b in notes)
    pad = 0.5  # 尾部留白
    mix = np.zeros(int((total_beats * beat + pad) * SR), dtype=np.float32)

    def put(sig, start):
        end = min(len(mix), start + len(sig))
        if end > start:
            mix[start:end] += sig[: end - start]

    # 节拍器: 每拍一个咔哒, 每小节第一拍为重音
    if with_metronome:
        pos = 0.0
        cnt = 0
        while pos < total_beats * beat:
            put(make_click(cnt % beats_per_bar == 0), int(pos * SR))
            pos += beat
            cnt += 1

    # 旋律
    t = 0.0
    for degree, octave, beats in notes:
        dur = beats * beat
        if degree != 0:  # 0 为休止符
            put(make_note(degree, octave, dur * 0.92), int(t * SR))
        t += dur

    peak = np.max(np.abs(mix)) or 1.0
    mix = mix / peak * 0.85
    return (mix * 32767).astype(np.int16)


def write_wav(path, pcm):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def split_bars(text):
    """按小节线切分谱面文本 -> [小节文本, ...]"""
    return [seg.strip() for seg in text.replace('\n', ' ').split('|')
            if seg.strip()]


class JianpuApp(App):
    def build(self):
        self.title = '简谱编辑器'
        self.sound = None
        self.temp_wav = os.path.join(tempfile.gettempdir(), 'jianpu_play.wav')
        self.playing = False
        self._clock_ev = None
        self._t0 = 0.0
        self._total_beats = 0.0
        self._beats_per_bar = 4
        self._bpm = 120
        self._bars_text = []

        root = BoxLayout(orientation='vertical', padding=8, spacing=6)

        root.add_widget(Label(
            text='简谱编辑 (1-7音符 +高-低 0休止 -延长 .附点 _半拍 |小节线)',
            size_hint_y=0.07))
        self.score = TextInput(text=SAMPLE_SONG, multiline=True,
                               font_size='18sp', size_hint_y=0.40)
        root.add_widget(self.score)

        # ---- 当前小节高亮区 ----
        hl = BoxLayout(size_hint_y=0.12, spacing=8)
        self.bar_label = Label(text='当前小节: (未播放)', font_size='20sp',
                               size_hint_x=2.2)
        with self.bar_label.canvas.before:
            Color(0.15, 0.35, 0.75, 1)
            self._bar_bg = Rectangle(pos=self.bar_label.pos,
                                     size=self.bar_label.size)
        self.bar_label.bind(
            pos=lambda i, v: setattr(self._bar_bg, 'pos', v),
            size=lambda i, v: setattr(self._bar_bg, 'size', v))
        hl.add_widget(self.bar_label)
        self.beat_label = Label(text='● ○ ○ ○', font_size='22sp')
        hl.add_widget(self.beat_label)
        root.add_widget(hl)

        # ---- 控制区 ----
        ctrl = BoxLayout(size_hint_y=0.09, spacing=8)
        ctrl.add_widget(Label(text='速度'))
        self.bpm_label = Label(text='120', size_hint_x=0.15)
        self.bpm = Slider(min=40, max=200, value=120, step=1)
        self.bpm.bind(value=self.on_bpm)
        ctrl.add_widget(self.bpm)
        ctrl.add_widget(self.bpm_label)
        ctrl.add_widget(Label(text='拍号'))
        self.meter = Spinner(text='4/4', values=['2/4', '3/4', '4/4', '6/8'],
                             size_hint_x=0.22)
        ctrl.add_widget(self.meter)
        root.add_widget(ctrl)

        # ---- 播放控制 ----
        btns = BoxLayout(size_hint_y=0.09, spacing=8)
        self.play_btn = Button(text='▶ 播放')
        self.play_btn.bind(on_press=self.play)
        stop_btn = Button(text='■ 停止')
        stop_btn.bind(on_press=self.stop)
        self.status = Label(text='就绪', size_hint_x=1.6)
        btns.add_widget(self.play_btn)
        btns.add_widget(stop_btn)
        btns.add_widget(self.status)
        root.add_widget(btns)
        return root

    def on_bpm(self, inst, val):
        self.bpm_label.text = str(int(val))

    # ---------- 播放控制 ----------

    def stop(self, *a):
        self.playing = False
        if self._clock_ev:
            self._clock_ev.cancel()
            self._clock_ev = None
        if self.sound:
            self.sound.stop()
            self.sound = None
        self.play_btn.disabled = False
        self._reset_highlight()
        self.status.text = '已停止'

    def play(self, *a):
        self.stop()
        notes = parse_jianpu(self.score.text)
        if not notes:
            self.status.text = '请先输入简谱'
            return
        self._bpm = int(self.bpm.value)
        self._beats_per_bar = int(self.meter.text.split('/')[0])
        try:
            pcm = render(notes, self._bpm, self._beats_per_bar,
                         with_metronome=True)
            write_wav(self.temp_wav, pcm)
            self.sound = SoundLoader.load(self.temp_wav)
            if not self.sound:
                self.status.text = '音频加载失败'
                return
            # 高亮状态初始化
            self._bars_text = split_bars(self.score.text)
            self._total_beats = sum(b for _, _, b in notes)
            self._t0 = time.time() + 0.15  # 稍延迟对齐启动
            self.sound.play()
            self.playing = True
            self.play_btn.disabled = True
            self._clock_ev = Clock.schedule_interval(self._update_highlight, 0.08)
            threading.Timer(len(pcm) / SR + 0.3, self._on_finished).start()
            self.status.text = '播放中... %d 个音符' % len(notes)
        except Exception as e:
            self.status.text = '错误: %s' % e

    def _on_finished(self):
        if self.playing:
            self.playing = False
            if self._clock_ev:
                self._clock_ev.cancel()
                self._clock_ev = None
            self.play_btn.disabled = False
            self._reset_highlight()
            self.status.text = '播放完毕'

    # ---------- 高亮更新 ----------

    def _update_highlight(self, dt):
        """每 80ms 根据已播放拍数计算当前小节/节拍并刷新 UI"""
        elapsed_beats = (time.time() - self._t0) * self._bpm / 60.0
        if elapsed_beats < 0:
            return
        bar = int(elapsed_beats // self._beats_per_bar)
        total_bars = int(np.ceil(self._total_beats / self._beats_per_bar))
        bar = min(bar, total_bars - 1)

        # 当前小节文本
        if bar < len(self._bars_text):
            text = self._bars_text[bar]
        else:
            text = '(%d/%d)' % (bar + 1, total_bars)
        self.bar_label.text = '[第%d小节]  %s' % (bar + 1, text)

        # 节拍指示灯: 当前拍实心, 其余空心
        beat_in_bar = int(elapsed_beats % self._beats_per_bar)
        dots = []
        for k in range(self._beats_per_bar):
            dots.append('●' if k == beat_in_bar else '○')
        self.beat_label.text = ' '.join(dots)

    def _reset_highlight(self):
        self.bar_label.text = '当前小节: (未播放)'
        self.beat_label.text = '○ ' * (self._beats_per_bar - 1) + '○'


if __name__ == '__main__':
    JianpuApp().run()
