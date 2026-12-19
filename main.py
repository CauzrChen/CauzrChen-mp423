#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import json
import shutil
import subprocess
import threading
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

from kivy.app import App
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.gridlayout import GridLayout
from kivy.uix.checkbox import CheckBox
from kivy.uix.popup import Popup
from kivy.uix.slider import Slider
from kivy.uix.screenmanager import ScreenManager, Screen

from android import mActivity
from android.storage import primary_external_storage_path
from android.permissions import request_permissions, Permission, check_permission
from jnius import autoclass

OUT_SUBDIR = "3gp_output"
_log_lock = threading.Lock()
MAX_LOG_BYTES = 512 * 1024


def _default_input_dir():
    try:
        return str(Path(primary_external_storage_path()) / "Download")
    except Exception:
        return "/storage/emulated/0/Download"


DEFAULT_CONFIG = {
    "workers": 1,
    "input_dir": _default_input_dir(),
    "output_dir": "",
    "video_codec": "mpeg4",
    "video_flags": "+mv4",
    "resolution": "176x144",
    "fps": "15",
    "video_bitrate": "128k",
    "pix_fmt": "yuv420p",
    "audio_codec": "aac",
    "volume": "-23dB",
    "audio_extra": "",
}


# ---------------- Android 权限 ----------------

def sdk_int():
    try:
        return int(autoclass("android.os.Build$VERSION").SDK_INT)
    except Exception:
        return 0


def has_all_files_access():
    if sdk_int() >= 30:
        try:
            return bool(autoclass("android.os.Environment").isExternalStorageManager())
        except Exception:
            return False
    try:
        return bool(check_permission(Permission.WRITE_EXTERNAL_STORAGE))
    except Exception:
        return False


def request_all_files_access():
    if sdk_int() >= 30:
        try:
            Intent = autoclass("android.content.Intent")
            Settings = autoclass("android.provider.Settings")
            Uri = autoclass("android.net.Uri")
            intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION)
            intent.setData(Uri.parse("package:" + mActivity.getPackageName()))
            mActivity.startActivity(intent)
            return
        except Exception as e:
            print("startActivity failed:", e)
    request_permissions([Permission.READ_EXTERNAL_STORAGE,
                         Permission.WRITE_EXTERNAL_STORAGE])


# ---------------- 路径 / 配置 ----------------

def app_private_dirs():
    ctx = mActivity.getApplicationContext()
    base = Path(ctx.getExternalFilesDir(None).getAbsolutePath())
    log = base / "log"
    tmp = base / "tmp"
    log.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    return log, tmp


def config_file_path():
    ctx = mActivity.getApplicationContext()
    base = Path(ctx.getExternalFilesDir(None).getAbsolutePath())
    return base / "config.json"


def find_ffmpeg():
    p = shutil.which("ffmpeg")
    return p if p else "ffmpeg"


class Config:
    def __init__(self):
        self.path = config_file_path()
        self.data = dict(DEFAULT_CONFIG)
        self.load()

    def load(self):
        try:
            if self.path.exists():
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                for k in DEFAULT_CONFIG:
                    if k in saved:
                        self.data[k] = saved[k]
        except Exception:
            pass

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception:
            pass

    def __getitem__(self, key):
        return self.data.get(key, DEFAULT_CONFIG[key])

    def __setitem__(self, key, value):
        self.data[key] = value

    def input_dir(self):
        p = str(self["input_dir"]).strip()
        return Path(p) if p else Path(DEFAULT_CONFIG["input_dir"])

    def output_dir(self):
        out = str(self["output_dir"]).strip()
        if not out:
            return self.input_dir() / OUT_SUBDIR
        return Path(out)


# ---------------- ffmpeg ----------------

def build_ffmpeg_args(ffmpeg, src, dst, cfg):
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
            "-i", str(src)]

    vcodec = str(cfg["video_codec"]).strip()
    if vcodec:
        args += ["-c:v", vcodec]
    vflags = str(cfg["video_flags"]).strip()
    if vflags:
        args += ["-flags", vflags]
    res = str(cfg["resolution"]).strip()
    if res:
        args += ["-s", res]
    fps = str(cfg["fps"]).strip()
    if fps:
        args += ["-r", fps]
    vbr = str(cfg["video_bitrate"]).strip()
    if vbr:
        args += ["-b:v", vbr]
    pix = str(cfg["pix_fmt"]).strip()
    if pix:
        args += ["-pix_fmt", pix]
    acodec = str(cfg["audio_codec"]).strip()
    if acodec:
        args += ["-c:a", acodec]
    vol = str(cfg["volume"]).strip()
    if vol:
        args += ["-af", f"volume={vol}"]
    aextra = str(cfg["audio_extra"]).strip()
    if aextra:
        args += aextra.split()

    args += [str(dst)]
    return args


def convert_one(ffmpeg, src, dst, cfg, log_path):
    args = build_ffmpeg_args(ffmpeg, src, dst, cfg)
    try:
        r = subprocess.run(args, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE)
        err = r.stderr.decode("utf-8", errors="replace").strip()
        rc = r.returncode
    except Exception as e:
        err, rc = str(e), -1

    if rc != 0:
        with _log_lock:
            with open(log_path, "a", encoding="utf-8") as f:
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                f.write(f"[{ts}] [FAIL] {src} exit={rc}\n")
                f.write(f"[CMD] {' '.join(args)}\n")
                f.write(err + "\n\n")
        return False
    return True


# ---------------- 屏幕 ----------------

class PermissionScreen(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        box = BoxLayout(orientation="vertical", padding=24, spacing=18)
        box.add_widget(Label(
            text="需要存储权限\n\n授权后才能扫描输入目录并写入输出目录",
            halign="center", valign="middle"))
        b1 = Button(text="授予权限", size_hint_y=None, height="60dp")
        b1.bind(on_release=lambda *_: request_all_files_access())
        b2 = Button(text="已授权，重新检查", size_hint_y=None, height="50dp")
        b2.bind(on_release=self.recheck)
        box.add_widget(b1)
        box.add_widget(b2)
        self.add_widget(box)

    def recheck(self, *a):
        if has_all_files_access():
            self.manager.current = "main"


class MainScreen(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.converting = False
        self.selected = {}
        self.mp4s = []
        self.input_dir = None
        self.output_dir = None
        self.log_dir = None
        self.tmp_dir = None
        self.ffmpeg = None

        root = BoxLayout(orientation="vertical", padding=8, spacing=6)

        top = BoxLayout(size_hint_y=None, height="48dp", spacing=4)
        self.btn_scan = Button(text="扫描")
        self.btn_scan.bind(on_release=self.do_scan)
        self.btn_all = Button(text="全选")
        self.btn_all.bind(on_release=self.do_select_all)
        self.btn_settings = Button(text="设置")
        self.btn_settings.bind(
            on_release=lambda *_: setattr(self.manager, "current", "settings"))
        self.btn_logs = Button(text="日志")
        self.btn_logs.bind(
            on_release=lambda *_: setattr(self.manager, "current", "logs"))
        top.add_widget(self.btn_scan)
        top.add_widget(self.btn_all)
        top.add_widget(self.btn_settings)
        top.add_widget(self.btn_logs)
        root.add_widget(top)

        self.path_label = Label(text="", font_size="10sp",
                                size_hint_y=None, height="60dp",
                                halign="left", valign="middle")
        self.path_label.bind(size=lambda l, *_: setattr(l, "text_size", l.size))
        root.add_widget(self.path_label)

        scroll = ScrollView()
        self.list = GridLayout(cols=1, size_hint_y=None, spacing=2)
        self.list.bind(minimum_height=self.list.setter("height"))
        scroll.add_widget(self.list)
        root.add_widget(scroll)

        self.btn_convert = Button(text="确认转换", size_hint_y=None, height="56dp")
        self.btn_convert.disabled = True
        self.btn_convert.bind(on_release=self.confirm_convert)
        root.add_widget(self.btn_convert)

        self.status = Label(text="点“扫描”加载文件", font_size="11sp",
                            size_hint_y=None, height="28dp")
        root.add_widget(self.status)

        self.add_widget(root)

    def _cfg(self):
        return App.get_running_app().config

    def _ensure_infra(self):
        if self.log_dir is None:
            self.log_dir, self.tmp_dir = app_private_dirs()
        if self.ffmpeg is None:
            self.ffmpeg = find_ffmpeg()

    def _refresh_paths(self):
        cfg = self._cfg()
        self.input_dir = cfg.input_dir()
        self.output_dir = cfg.output_dir()
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            self.status.text = f"输出目录创建失败: {e}"
        self.path_label.text = (
            f"输入: {self.input_dir} (仅根目录)\n"
            f"输出: {self.output_dir}\n"
            f"并发: {cfg['workers']} | {cfg['video_codec']} "
            f"{cfg['resolution']}@{cfg['fps']}fps {cfg['video_bitrate']} "
            f"| {cfg['audio_codec']} vol={cfg['volume']}")

    def on_enter(self):
        self._ensure_infra()
        if not self.converting:
            self._refresh_paths()
            self.do_scan()

    def do_scan(self, *a):
        self._ensure_infra()
        if self.input_dir is None:
            self._refresh_paths()
        self.list.clear_widgets()
        self.selected.clear()
        try:
            self.mp4s = sorted(
                p for p in self.input_dir.iterdir()
                if p.is_file() and p.suffix.lower() == ".mp4"
            )
        except Exception as e:
            self.status.text = f"扫描失败: {e}"
            self.btn_convert.disabled = True
            return

        if not self.mp4s:
            self.status.text = f"{self.input_dir} 根目录没有 mp4"
            self.btn_convert.disabled = True
            return

        for p in self.mp4s:
            row = BoxLayout(size_hint_y=None, height="44dp")
            dst = self.output_dir / (p.stem + ".3gp")
            done = dst.exists()
            cb = CheckBox(active=not done, disabled=done,
                          size_hint_x=None, width="44dp")
            lbl = Label(text=("✔ " if done else "") + p.name,
                        font_size="12sp", halign="left", valign="middle")
            lbl.bind(size=lambda l, *_: setattr(l, "text_size", l.size))
            row.add_widget(cb)
            row.add_widget(lbl)
            self.list.add_widget(row)
            self.selected[p.name] = cb

        self.status.text = f"找到 {len(self.mp4s)} 个 mp4"
        self.btn_convert.disabled = False

    def do_select_all(self, *a):
        for cb in self.selected.values():
            if not cb.disabled:
                cb.active = True

    def confirm_convert(self, *a):
        cfg = self._cfg()
        todo = [p for p in self.mp4s
                if self.selected.get(p.name) and self.selected[p.name].active
                and not (self.output_dir / (p.stem + ".3gp")).exists()]
        if not todo:
            self.status.text = "没有待转换文件"
            return
        content = BoxLayout(orientation="vertical", padding=10, spacing=10)
        content.add_widget(Label(
            text=f"确认转换 {len(todo)} 个文件？\n并发: {cfg['workers']}"))
        btns = BoxLayout(size_hint_y=None, height="48dp", spacing=8)
        yes = Button(text="确认")
        no = Button(text="取消")
        btns.add_widget(yes)
        btns.add_widget(no)
        content.add_widget(btns)
        pop = Popup(title="确认", content=content, size_hint=(0.85, 0.45))
        yes.bind(on_release=lambda *_: (pop.dismiss(), self.start_convert(todo)))
        no.bind(on_release=lambda *_: pop.dismiss())
        pop.open()

    def start_convert(self, todo):
        cfg = self._cfg()
        self.converting = True
        self.btn_scan.disabled = True
        self.btn_settings.disabled = True
        self.btn_logs.disabled = True
        self.btn_convert.disabled = True
        self.status.text = "转换中..."
        log_path = self.log_dir / (datetime.now().strftime("%Y%m%d_%H%M%S") + ".log")

        workers = max(1, min(int(cfg["workers"]), len(todo)))
        cfg_snapshot = dict(cfg.data)

        def work():
            done = fail = 0
            lock = threading.Lock()

            def one(src):
                nonlocal done, fail
                dst = self.output_dir / (src.stem + ".3gp")
                ok = convert_one(self.ffmpeg, src, dst, cfg_snapshot, log_path)
                with lock:
                    if ok:
                        done += 1
                    else:
                        fail += 1
                    d, f = done, fail
                Clock.schedule_once(lambda dt: setattr(
                    self.status, "text",
                    f"进度 {d + f}/{len(todo)} (成功 {d}, 失败 {f})"))

            with ThreadPoolExecutor(max_workers=workers) as ex:
                list(ex.map(one, todo))
            Clock.schedule_once(lambda dt: self.finish(done, fail, log_path))

        threading.Thread(target=work, daemon=True).start()

    def finish(self, done, fail, log_path):
        self.converting = False
        self.btn_scan.disabled = False
        self.btn_settings.disabled = False
        self.btn_logs.disabled = False
        self.status.text = f"完成: 成功 {done}, 失败 {fail} | 日志 {log_path.name}"
        self.do_scan()


class SettingsScreen(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.fields = {}

        root = BoxLayout(orientation="vertical", padding=8, spacing=6)

        top = BoxLayout(size_hint_y=None, height="44dp", spacing=6)
        back = Button(text="← 返回", size_hint_x=None, width="96dp")
        back.bind(on_release=lambda *_: setattr(self.manager, "current", "main"))
        title = Label(text="设置")
        reset = Button(text="恢复默认", size_hint_x=None, width="96dp")
        reset.bind(on_release=self.restore_defaults)
        top.add_widget(back)
        top.add_widget(title)
        top.add_widget(reset)
        root.add_widget(top)

        scroll = ScrollView()
        form = BoxLayout(orientation="vertical", size_hint_y=None,
                         spacing=6, padding=4)
        form.bind(minimum_height=form.setter("height"))
        self._build_form(form)
        scroll.add_widget(form)
        root.add_widget(scroll)

        save = Button(text="保存设置", size_hint_y=None, height="52dp")
        save.bind(on_release=self.save_settings)
        root.add_widget(save)

        self.add_widget(root)

    def _row(self, label_text, widget):
        row = BoxLayout(orientation="horizontal", size_hint_y=None,
                        height="42dp", spacing=6)
        lbl = Label(text=label_text, size_hint_x=None, width="120dp",
                    halign="left", valign="middle", font_size="12sp")
        lbl.bind(size=lambda l, *_: setattr(l, "text_size", l.size))
        row.add_widget(lbl)
        row.add_widget(widget)
        return row

    def _note(self, text):
        lbl = Label(text=text, size_hint_y=None, height="22dp",
                    font_size="10sp", color=(0.55, 0.55, 0.55, 1),
                    halign="left", valign="middle")
        lbl.bind(size=lambda l, *_: setattr(l, "text_size", l.size))
        return lbl

    def _text_field(self, form, key, label, hint="", note=None):
        ti = TextInput(text="", hint_text=hint, multiline=False,
                       size_hint_y=None, height="42dp", font_size="12sp")
        self.fields[key] = ti
        form.add_widget(self._row(label, ti))
        if note:
            form.add_widget(self._note(note))
        return ti

    def _build_form(self, form):
        self._text_field(form, "input_dir", "输入目录",
                         hint="/storage/emulated/0/Download",
                         note="只扫描该目录根层级的 mp4，不递归子目录")
        self._text_field(form, "output_dir", "输出目录",
                         hint="留空 = 输入目录/3gp_output",
                         note="留空则默认使用 输入目录/3gp_output")

        worker_row = BoxLayout(orientation="horizontal", spacing=6,
                               size_hint_y=None, height="44dp")
        self.workers_label = Label(text="1", size_hint_x=None, width="36dp",
                                   font_size="12sp")
        self.workers_slider = Slider(min=1, max=8, step=1, value=1)
        self.workers_slider.bind(
            value=lambda inst, v: setattr(self.workers_label, "text", str(int(v))))
        worker_row.add_widget(self.workers_label)
        worker_row.add_widget(self.workers_slider)
        form.add_widget(self._row("最大并发数", worker_row))
        max_w = max(1, os.cpu_count() or 1)
        form.add_widget(self._note(f"范围 1 ~ {max_w}（手机核心数），默认 1"))

        self._text_field(form, "video_codec", "视频编码器", hint="mpeg4",
                         note="如 mpeg4 / libx264；留空 = 不传 -c:v")
        self._text_field(form, "video_flags", "视频 flags", hint="+mv4",
                         note="如 +mv4；留空 = 不传 -flags")
        self._text_field(form, "resolution", "分辨率", hint="176x144",
                         note="如 176x144 / 320x240；留空 = 保持原分辨率")
        self._text_field(form, "fps", "帧率", hint="15",
                         note="如 15；留空 = 保持原帧率")
        self._text_field(form, "video_bitrate", "视频码率", hint="128k",
                         note="如 128k / 256k")
        self._text_field(form, "pix_fmt", "像素格式", hint="yuv420p")

        self._text_field(form, "audio_codec", "音频编码器", hint="aac",
                         note="如 aac / libfdk_aac / libmp3lame")
        self._text_field(form, "volume", "音量", hint="-23dB",
                         note="作为 volume 滤镜参数，如 -23dB / 0dB / -6dB")
        self._text_field(form, "audio_extra", "音频额外参数",
                         hint="(可选，如 -ac 1 -ar 8000)",
                         note="空格分隔的参数串，追加在音频参数之后")

    def on_pre_enter(self):
        cfg = App.get_running_app().config
        for key, ti in self.fields.items():
            ti.text = str(cfg[key])
        max_w = max(1, os.cpu_count() or 1)
        self.workers_slider.max = max_w
        w = max(1, min(int(cfg["workers"]), max_w))
        self.workers_slider.value = w
        self.workers_label.text = str(w)

    def save_settings(self, *a):
        cfg = App.get_running_app().config
        for key, ti in self.fields.items():
            cfg[key] = ti.text.strip()
        max_w = max(1, os.cpu_count() or 1)
        cfg["workers"] = max(1, min(max_w, int(self.workers_slider.value)))
        cfg.save()
        self.manager.current = "main"

    def restore_defaults(self, *a):
        for key, ti in self.fields.items():
            ti.text = str(DEFAULT_CONFIG[key])
        max_w = max(1, os.cpu_count() or 1)
        self.workers_slider.max = max_w
        self.workers_slider.value = DEFAULT_CONFIG["workers"]
        self.workers_label.text = str(DEFAULT_CONFIG["workers"])


class LogListScreen(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        root = BoxLayout(orientation="vertical", padding=8, spacing=6)

        top = BoxLayout(size_hint_y=None, height="44dp", spacing=6)
        back = Button(text="← 返回", size_hint_x=None, width="96dp")
        back.bind(on_release=lambda *_: setattr(self.manager, "current", "main"))
        title = Label(text="日志")
        refresh = Button(text="刷新", size_hint_x=None, width="72dp")
        refresh.bind(on_release=lambda *_: self.reload())
        top.add_widget(back)
        top.add_widget(title)
        top.add_widget(refresh)
        root.add_widget(top)

        latest = Button(text="打开最新日志", size_hint_y=None, height="44dp")
        latest.bind(on_release=self.open_latest)
        root.add_widget(latest)

        self.path_label = Label(text="", font_size="10sp",
                                size_hint_y=None, height="22dp")
        root.add_widget(self.path_label)

        scroll = ScrollView()
        self.list = GridLayout(cols=1, size_hint_y=None, spacing=2)
        self.list.bind(minimum_height=self.list.setter("height"))
        scroll.add_widget(self.list)
        root.add_widget(scroll)

        self.add_widget(root)

    def on_pre_enter(self):
        self.reload()

    def _all_logs(self):
        log_dir, _ = app_private_dirs()
        files = [p for p in log_dir.iterdir()
                 if p.is_file() and p.suffix == ".log"]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return log_dir, files

    def reload(self):
        self.list.clear_widgets()
        try:
            log_dir, files = self._all_logs()
        except Exception as e:
            self.path_label.text = f"日志目录: {app_private_dirs()[0]}"
            self.list.add_widget(Label(text=f"读取失败: {e}",
                                       color=(1, 0.4, 0.4, 1)))
            return

        self.path_label.text = f"日志目录: {log_dir}"
        if not files:
            self.list.add_widget(Label(text="暂无日志文件",
                                       color=(0.6, 0.6, 0.6, 1)))
            return

        for p in files:
            try:
                size = p.stat().st_size
            except Exception:
                size = 0
            ts = datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M")
            btn = Button(
                text=f"{p.name}\n{ts}  {size} 字节",
                size_hint_y=None, height="56dp",
                halign="left", valign="middle", font_size="12sp")
            btn.bind(size=lambda b, *_: setattr(b, "text_size", b.size))
            btn.bind(on_release=lambda inst, path=p: self.open_file(path))
            self.list.add_widget(btn)

    def open_latest(self, *a):
        try:
            _, files = self._all_logs()
        except Exception:
            files = []
        if not files:
            return
        self.open_file(files[0])

    def open_file(self, path):
        lv = self.manager.get_screen("logview")
        lv.load(path)
        self.manager.current = "logview"


class LogViewScreen(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.current_path = None

        root = BoxLayout(orientation="vertical", padding=8, spacing=6)

        top = BoxLayout(size_hint_y=None, height="44dp", spacing=6)
        back = Button(text="← 返回", size_hint_x=None, width="96dp")
        back.bind(on_release=lambda *_: setattr(self.manager, "current", "logs"))
        self.title = Label(text="", font_size="12sp")
        del_btn = Button(text="删除", size_hint_x=None, width="72dp")
        del_btn.bind(on_release=self.delete_current)
        top.add_widget(back)
        top.add_widget(self.title)
        top.add_widget(del_btn)
        root.add_widget(top)

        self.info = Label(text="", font_size="10sp",
                          size_hint_y=None, height="22dp",
                          color=(0.6, 0.6, 0.6, 1))
        root.add_widget(self.info)

        self.text = TextInput(
            readonly=True, font_size="11sp",
            background_color=(0.08, 0.08, 0.08, 1),
            foreground_color=(0.9, 0.9, 0.9, 1),
            cursor_color=(1, 1, 1, 0.3))
        root.add_widget(self.text)

        self.add_widget(root)

    def load(self, path):
        self.current_path = path
        self.title.text = path.name
        try:
            data = path.read_bytes()
            if len(data) > MAX_LOG_BYTES:
                self.info.text = (f"文件过大 ({len(data)} 字节)，"
                                  f"仅显示末尾 {MAX_LOG_BYTES // 1024} KB")
                data = data[-MAX_LOG_BYTES:]
            else:
                self.info.text = f"{len(data)} 字节"
            self.text.text = data.decode("utf-8", errors="replace")
        except Exception as e:
            self.text.text = f"读取失败: {e}"
            self.info.text = ""

    def delete_current(self, *a):
        if not self.current_path or not self.current_path.exists():
            return
        content = BoxLayout(orientation="vertical", padding=10, spacing=10)
        content.add_widget(Label(text=f"删除 {self.current_path.name} ？"))
        btns = BoxLayout(size_hint_y=None, height="44dp", spacing=8)
        yes = Button(text="删除")
        no = Button(text="取消")
        btns.add_widget(yes)
        btns.add_widget(no)
        content.add_widget(btns)
        pop = Popup(title="确认", content=content, size_hint=(0.8, 0.35))

        def do_del(*_):
            try:
                self.current_path.unlink()
            except Exception:
                pass
            pop.dismiss()
            self.manager.current = "logs"

        yes.bind(on_release=do_del)
        no.bind(on_release=lambda *_: pop.dismiss())
        pop.open()


# ---------------- App ----------------

class Mp4To3gpApp(App):
    def build(self):
        self.config = Config()
        sm = ScreenManager()
        sm.add_widget(PermissionScreen(name="perm"))
        sm.add_widget(MainScreen(name="main"))
        sm.add_widget(SettingsScreen(name="settings"))
        sm.add_widget(LogListScreen(name="logs"))
        sm.add_widget(LogViewScreen(name="logview"))
        self.sm = sm

        def check(*a):
            if has_all_files_access():
                sm.current = "main"
            else:
                sm.current = "perm"

        Clock.schedule_once(check, 0.3)
        return sm

    def on_resume(self):
        if hasattr(self, "sm") and self.sm.current == "perm":
            if has_all_files_access():
                self.sm.current = "main"


if __name__ == "__main__":
    Mp4To3gpApp().run()