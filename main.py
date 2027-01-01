"""
简谱编辑器 App (修复调试版)
"""

from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.slider import Slider
from kivy.uix.spinner import Spinner
from kivy.uix.popup import Popup
from kivy.core.window import Window
from kivy.clock import Clock
from kivy.graphics import Color, Line
from kivy.metrics import dp
import threading
import time
import math

# ---- 音频后端检测 ----
try:
    import numpy as np
    import sounddevice as sd
    HAS_SOUND = True
except Exception as e:
    HAS_SOUND = False
    np = None
    print(f"[警告] sounddevice 不可用 ({e})，将用无声模式")
    print("       安装命令: pip install sounddevice numpy")


# ==================== 数据模型 ====================

class Note:
    def __init__(self, pitch="1", duration=1, octave=0):
        self.pitch = pitch          # "0"~"7"
        self.duration = duration    # 1=四分, 2=八分, 4=十六分
        self.octave = octave        # -1/0/1
    def __repr__(self):
        return f"Note({self.pitch}, dur={self.duration}, oct={self.octave})"


def note_to_freq(pitch, octave):
    """简谱 → 频率(Hz)。中音1 = C4 = 261.63Hz"""
    if pitch == "0":
        return 0.0
    semitones_map = {"1":0, "2":2, "3":4, "4":5, "5":7, "6":9, "7":11}
    if pitch not in semitones_map:
        return 0.0
    base_freq = 261.63  # C4
    semitones = semitones_map[pitch] + octave * 12
    return base_freq * (2 ** (semitones / 12.0))


# ==================== 音频引擎 ====================

class AudioEngine:
    def __init__(self):
        self.sample_rate = 44100
        self.bpm = 90
        self.time_sig_num = 4
        self.time_sig_den = 4
        self.playing = False
        self._stop_event = threading.Event()
        self._thread = None

    def _gen_click(self, freq=1000, duration=0.04, volume=0.5):
        n = int(self.sample_rate * duration)
        if n <= 0:
            return np.zeros(1, dtype=np.float32)
        t = np.linspace(0, duration, n, endpoint=False)
        return (np.sin(2*np.pi*freq*t) * np.exp(-t*50) * volume).astype(np.float32)

    def _gen_note(self, freq, duration, volume=0.3):
        n = int(self.sample_rate * duration)
        if n <= 0 or freq <= 0:
            return np.zeros(max(1, n), dtype=np.float32)
        t = np.linspace(0, duration, n, endpoint=False)
        env = np.ones(n) * 0.9
        a_n = min(int(0.015 * self.sample_rate), n // 4)
        r_n = min(int(0.08 * self.sample_rate), n // 3)
        if a_n > 0: env[:a_n] = np.linspace(0, 1, a_n)
        if r_n > 0: env[-r_n:] = np.linspace(1, 0, r_n)
        wave = (np.sin(2*np.pi*freq*t) * 0.7
                + np.sin(2*np.pi*freq*2*t) * 0.15
                + np.sin(2*np.pi*freq*3*t) * 0.08) * env * volume
        return wave.astype(np.float32)

    def _play_sound(self, wave):
        if HAS_SOUND and wave is not None and len(wave) > 0:
            try:
                sd.play(wave, self.sample_rate, blocking=False)
            except Exception as e:
                print(f"[audio] 播放错误: {e}")

    def start_metronome(self, on_beat=None):
        self.stop()
        self._stop_event.clear()
        self.playing = True

        def run():
            beat_sec = 60.0 / self.bpm
            beat_idx = 0
            t0 = time.perf_counter()
            while not self._stop_event.is_set():
                is_accent = (beat_idx % self.time_sig_num == 0)
                click = self._gen_click(1500 if is_accent else 1000,
                                        0.04,
                                        0.6 if is_accent else 0.35)
                self._play_sound(click)
                if on_beat:
                    Clock.schedule_once(lambda dt, i=beat_idx: on_beat(i), 0)
                # 用绝对时间防止漂移
                target = t0 + (beat_idx + 1) * beat_sec
                wait = target - time.perf_counter()
                if wait > 0:
                    if self._stop_event.wait(wait):
                        break
                beat_idx += 1

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def start_score(self, notes, on_note=None, on_beat=None):
        self.stop()
        self._stop_event.clear()
        self.playing = True

        def run():
            beat_sec = 60.0 / self.bpm
            t0 = time.perf_counter()

            # 节拍器线程
            def metronome():
                i = 0
                while not self._stop_event.is_set():
                    is_accent = (i % self.time_sig_num == 0)
                    click = self._gen_click(1500 if is_accent else 1000,
                                            0.04,
                                            0.45 if is_accent else 0.25)
                    self._play_sound(click)
                    if on_beat:
                        Clock.schedule_once(lambda dt, bi=i: on_beat(bi), 0)
                    target = t0 + (i + 1) * beat_sec
                    wait = target - time.perf_counter()
                    if wait > 0:
                        if self._stop_event.wait(wait):
                            break
                    i += 1

            mthread = threading.Thread(target=metronome, daemon=True)
            mthread.start()

            # 音符播放
            cur_t = t0
            for idx, note in enumerate(notes):
                if self._stop_event.is_set():
                    break
                dur_sec = beat_sec / note.duration   # ★ 修复：除以 duration
                freq = note_to_freq(note.pitch, note.octave)
                if note.pitch != "0" and freq > 0:
                    wave = self._gen_note(freq, dur_sec * 0.92, 0.3)
                    self._play_sound(wave)
                if on_note:
                    Clock.schedule_once(lambda dt, i=idx: on_note(i), 0)
                cur_t += dur_sec
                wait = cur_t - time.perf_counter()
                if wait > 0:
                    if self._stop_event.wait(wait):
                        break

            self._stop_event.set()
            self.playing = False

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        self.playing = False
        if HAS_SOUND:
            try:
                sd.stop()
            except Exception:
                pass


# ==================== 音符显示控件 ====================

class NoteDisplay(Label):
    """显示单个音符：八度点 + 下画线（用canvas画）"""
    def __init__(self, note=None, **kwargs):
        super().__init__(**kwargs)
        self.note = note
        self.markup = True
        self.font_size = dp(30)
        self.size_hint = (None, 1)
        self.width = dp(52)
        self.halign = "center"
        self.valign = "middle"
        self.color = (0, 0, 0, 1)
        self._build_text()
        self.bind(pos=self._redraw, size=self._redraw)

    def _build_text(self):
        if not self.note:
            self.text = ""
            return
        pitch = self.note.pitch
        # 八度点：用中文标点风格的"·"和"‥"更兼容手机字体
        # 用 ASCII 简化保证跨平台
        oct_dot = ""
        if self.note.octave == 1:
            oct_dot = "[size=14]·[/size]"        # 高音：上点（用普通点近似）
        elif self.note.octave == -1:
            oct_dot = "[size=14]‗[/size]"        # 低音：下点
        self.text = f"[b]{pitch}[/b]{oct_dot}"

    def _redraw(self, *args):
        self.canvas.after.clear()
        if not self.note:
            return
        if self.note.duration not in (2, 4):
            return
        count = 1 if self.note.duration == 2 else 2
        with self.canvas.after:
            Color(0, 0, 0, 1)
            # 下画线在字符下方偏下位置
            base_y = self.y + self.height * 0.18
            for i in range(count):
                y = base_y - i * dp(5)
                Line(points=[self.x + dp(10), y,
                             self.right - dp(10), y],
                     width=dp(1.5))


# ==================== 主布局 ====================

class MainLayout(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical",
                         padding=dp(8), spacing=dp(6), **kwargs)
        self.notes = []
        self.engine = AudioEngine()
        self.current_octave = 0
        self.current_duration = 1
        self._note_widgets = []
        self._build_ui()

    def _build_ui(self):
        # 标题
        self.add_widget(Label(text="🎵 简谱编辑器", font_size=dp(22),
                              size_hint=(1, None), height=dp(40)))

        # 速度 + 拍号
        ctrl = BoxLayout(size_hint=(1, None), height=dp(92), spacing=dp(8))
        speed_col = BoxLayout(orientation="vertical")
        speed_col.add_widget(Label(text="速度 (BPM)", size_hint=(1, None),
                                    height=dp(22), font_size=dp(13)))
        self.bpm_label = Label(text="90", size_hint=(1, None),
                               height=dp(28), font_size=dp(18),
                               bold=True)
        speed_col.add_widget(self.bpm_label)
        self.bpm_slider = Slider(min=40, max=200, value=90, step=1,
                                  size_hint=(1, None), height=dp(36))
        self.bpm_slider.bind(value=self._on_bpm)
        speed_col.add_widget(self.bpm_slider)
        ctrl.add_widget(speed_col)

        sig_col = BoxLayout(orientation="vertical")
        sig_col.add_widget(Label(text="拍号", size_hint=(1, None),
                                  height=dp(22), font_size=dp(13)))
        self.sig_spinner = Spinner(text="4/4",
                                    values=("2/4", "3/4", "4/4", "6/8"),
                                    size_hint=(1, None), height=dp(60))
        self.sig_spinner.bind(text=self._on_sig)
        sig_col.add_widget(self.sig_spinner)
        ctrl.add_widget(sig_col)
        self.add_widget(ctrl)

        # 乐谱区
        self.add_widget(Label(text="乐谱", size_hint=(1, None),
                              height=dp(22), font_size=dp(13),
                              color=(0.5, 0.5, 0.5, 1)))
        score_scroll = ScrollView(size_hint=(1, 0.28),
                                   do_scroll_x=True, do_scroll_y=False,
                                   bar_width=dp(3))
        self.score_box = BoxLayout(orientation="horizontal",
                                    size_hint=(None, 1),
                                    spacing=dp(2), padding=dp(8))
        self.score_box.bind(minimum_width=self.score_box.setter("width"))
        score_scroll.add_widget(self.score_box)
        self.add_widget(score_scroll)

        # 音高按钮
        self.add_widget(Label(text="音高", size_hint=(1, None),
                              height=dp(22), font_size=dp(13),
                              color=(0.5, 0.5, 0.5, 1)))
        pitch_grid = GridLayout(cols=8, size_hint=(1, None),
                                height=dp(60), spacing=dp(4))
        for p in ["0", "1", "2", "3", "4", "5", "6", "7"]:
            btn = Button(text=p, font_size=dp(20))
            btn.bind(on_release=lambda b, pp=p: self.add_note(pp))
            pitch_grid.add_widget(btn)
        self.add_widget(pitch_grid)

        # 八度
        oct_row = BoxLayout(size_hint=(1, None), height=dp(46), spacing=dp(4))
        oct_row.add_widget(Label(text="八度", size_hint=(0.15, 1),
                                  font_size=dp(13)))
        self.oct_btns = []
        for label, val in [("低音₋", -1), ("中音", 0), ("高音₊", 1)]:
            btn = Button(text=label, font_size=dp(14))
            btn.bind(on_release=lambda b, v=val: self._set_octave(v, b))
            oct_row.add_widget(btn)
            self.oct_btns.append((val, btn))
        self.add_widget(oct_row)

        # 时值
        dur_row = BoxLayout(size_hint=(1, None), height=dp(46), spacing=dp(4))
        dur_row.add_widget(Label(text="时值", size_hint=(0.15, 1),
                                  font_size=dp(13)))
        self.dur_btns = []
        for label, val in [("四分", 1), ("八分", 2), ("十六分", 4)]:
            btn = Button(text=label, font_size=dp(14))
            btn.bind(on_release=lambda b, v=val: self._set_dur(v, b))
            dur_row.add_widget(btn)
            self.dur_btns.append((val, btn))
        self.add_widget(dur_row)

        # 播放控制
        play_row = BoxLayout(size_hint=(1, None), height=dp(56), spacing=dp(6))
        self.play_btn = Button(text="▶ 播放乐谱", font_size=dp(15),
                                background_color=(0.3, 0.7, 0.3, 1))
        self.play_btn.bind(on_release=self._on_play_score)
        play_row.add_widget(self.play_btn)
        self.metro_btn = Button(text="🥁 节拍器", font_size=dp(15),
                                 background_color=(0.3, 0.5, 0.8, 1))
        self.metro_btn.bind(on_release=self._on_play_metronome)
        play_row.add_widget(self.metro_btn)
        self.stop_btn = Button(text="■ 停止", font_size=dp(15),
                                background_color=(0.8, 0.3, 0.3, 1))
        self.stop_btn.bind(on_release=self._on_stop)
        play_row.add_widget(self.stop_btn)
        self.add_widget(play_row)

        # 编辑
        edit_row = BoxLayout(size_hint=(1, None), height=dp(44), spacing=dp(6))
        clear_btn = Button(text="🗑 清空", font_size=dp(14))
        clear_btn.bind(on_release=lambda *a: self._clear())
        edit_row.add_widget(clear_btn)
        del_btn = Button(text="⌫ 删除末尾", font_size=dp(14))
        del_btn.bind(on_release=lambda *a: self._del_last())
        edit_row.add_widget(del_btn)
        self.add_widget(edit_row)

        # 状态栏
        self.status = Label(text="就绪", size_hint=(1, None),
                            height=dp(22), font_size=dp(12),
                            color=(0.4, 0.4, 0.4, 1))
        self.add_widget(self.status)

        # 默认高亮
        self._set_octave(0, dict(self.oct_btns)[0])
        self._set_dur(1, dict(self.dur_btns)[1])

    # ---------- 事件 ----------
    def _on_bpm(self, inst, val):
        v = int(val)
        self.bpm_label.text = str(v)
        self.engine.bpm = v

    def _on_sig(self, spinner, text):
        try:
            num, den = text.split("/")
            self.engine.time_sig_num = int(num)
            self.engine.time_sig_den = int(den)
        except Exception:
            pass

    def _set_octave(self, val, btn_or_val):
        self.current_octave = val
        for v, b in self.oct_btns:
            b.background_color = (0.4, 0.75, 1, 1) if v == val else (1, 1, 1, 1)
        self.status.text = f"八度: {['低音','中音','高音'][val+1]}"

    def _set_dur(self, val, btn_or_val):
        self.current_duration = val
        for v, b in self.dur_btns:
            b.background_color = (1, 0.7, 0.3, 1) if v == val else (1, 1, 1, 1)
        names = {1: "四分音符", 2: "八分音符(下画线)", 4: "十六分音符(双下画线)"}
        self.status.text = f"时值: {names[val]}"

    def add_note(self, pitch):
        note = Note(pitch=pitch,
                    duration=self.current_duration,
                    octave=self.current_octave)
        self.notes.append(note)
        self._refresh_score()
        self.status.text = f"已添加: {pitch} (共 {len(self.notes)} 个音符)"

    def _refresh_score(self):
        self.score_box.clear_widgets()
        self._note_widgets.clear()
        for note in self.notes:
            nd = NoteDisplay(note=note)
            self.score_box.add_widget(nd)
            self._note_widgets.append(nd)

    def _clear(self):
        self.notes.clear()
        self._refresh_score()
        self.status.text = "已清空"

    def _del_last(self):
        if self.notes:
            self.notes.pop()
            self._refresh_score()
            self.status.text = f"已删除，剩 {len(self.notes)} 个"

    def _on_play_score(self, *a):
        if not self.notes:
            self._popup("提示", "请先添加音符！")
            return
        self.engine.bpm = int(self.bpm_slider.value)
        self._set_play_ui(True)
        self.status.text = f"播放中... ({len(self.notes)} 音符, {self.engine.bpm} BPM)"
        self.engine.start_score(self.notes,
                                 on_note=self._highlight_note,
                                 on_beat=self._highlight_beat)
        # 播放结束后恢复
        Clock.schedule_interval(self._check_finished, 0.1)

    def _on_play_metronome(self, *a):
        self.engine.bpm = int(self.bpm_slider.value)
        self._set_play_ui(True)
        self.status.text = f"节拍器: {self.engine.bpm} BPM, {self.engine.time_sig_num}/{self.engine.time_sig_den}"
        self.engine.start_metronome(on_beat=self._highlight_beat)

    def _on_stop(self, *a):
        self.engine.stop()
        self._set_play_ui(False)
        self._reset_note_colors()
        self.status.text = "已停止"

    def _set_play_ui(self, playing):
        self.play_btn.disabled = playing
        self.metro_btn.disabled = playing

    def _check_finished(self, dt):
        if not self.engine.playing:
            self._set_play_ui(False)
            self._reset_note_colors()
            self.status.text = "播放完成"
            return False
        return True

    def _highlight_note(self, idx):
        try:
            for i, w in enumerate(self._note_widgets):
                w.color = (1, 0.2, 0.2, 1) if i == idx else (0, 0, 0, 1)
        except Exception:
            pass

    def _highlight_beat(self, idx):
        # 每拍闪烁标题
        pass

    def _reset_note_colors(self):
        for w in self._note_widgets:
            w.color = (0, 0, 0, 1)

    def _popup(self, title, msg):
        Popup(title=title,
              content=Label(text=msg),
              size_hint=(0.6, 0.25)).open()


# ==================== App ====================

class JianpuApp(App):
    def build(self):
        Window.clearcolor = (0.97, 0.97, 0.95, 1)
        if not HAS_SOUND:
            self._show_audio_warning()
        return MainLayout()

    def _show_audio_warning(self):
        def show(dt):
            p = Popup(title="音频警告",
                      content=Label(text="未检测到 sounddevice 库\n"
                                         "将运行在无声模式\n\n"
                                         "安装: pip install sounddevice numpy"),
                      size_hint=(0.7, 0.4))
            p.open()
        Clock.schedule_once(show, 0.5)


if __name__ == "__main__":
    JianpuApp().run()