#!/usr/bin/env python3
"""
SRT Visual Editor  —  with Undo/Redo
=====================================
Requirements: pip install PyQt6
Usage:        python srt_editor.py
"""

import re, sys, os, copy
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog, QScrollArea, QFrame,
    QStackedWidget
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QShortcut, QKeySequence

# ── Colours ───────────────────────────────────────────────────────────────────
BG      = "#1e1e1e"
SURFACE = "#2a2a2a"
MUTED   = "#888888"
TEXT    = "#e8e8e8"

CHIP_DEFAULT = ("#2a2a2a", "#555555", TEXT)
CHIP_FIRST   = ("#333333", "#555555", MUTED)
CHIP_BREAK   = ("#1a3a5c", "#378ADD", "#82bfff")
CHIP_LEFT    = ("#3a1a0a", "#D85A30", "#f0a07a")
CHIP_RIGHT   = ("#0a2a1a", "#1D9E75", "#5fd4a8")
CHIP_SPLIT   = ("#0d3322", "#1D9E75", "#5fd4a8")

# ── SRT helpers ───────────────────────────────────────────────────────────────
def tc_to_ms(tc):
    h, m, rest = tc.split(":"); s, ms = rest.split(",")
    return int(h)*3600000+int(m)*60000+int(s)*1000+int(ms)

def ms_to_tc(ms):
    ms = max(0, int(ms))
    h = ms//3600000; ms %= 3600000
    m = ms//60000;   ms %= 60000
    s = ms//1000;    ms %= 1000
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def parse_srt(content):
    content = re.sub(r"\(Transcribed by TurboScribe\..*?\)\s*", "", content)
    words = []
    for block in content.strip().split("\n\n"):
        lines = block.strip().splitlines()
        if len(lines) < 3: continue
        m = re.match(r"(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})", lines[1].strip())
        if not m: continue
        text = " ".join(l.strip() for l in lines[2:]).strip()
        if text:
            words.append({"start": tc_to_ms(m.group(1)), "end": tc_to_ms(m.group(2)), "text": text})
    return words

def auto_sent_breaks(words):
    b = {0}
    for i in range(1, len(words)):
        if words[i]["start"]-words[i-1]["end"] > 300 or re.search(r"[.!?]$", words[i-1]["text"]):
            b.add(i)
    return b

def auto_split_pt(ws):
    chars = len("".join(w["text"] for w in ws[:3]))
    return min(3 if chars > 19 else 4, len(ws)-1)

def make_groups(words, breaks):
    groups, cur = [], []
    for i, w in enumerate(words):
        if i > 0 and i in breaks:
            groups.append(cur); cur = []
        cur.append((i, w))
    if cur: groups.append(cur)
    return groups

def build_entries(groups, split_pts):
    eL, eR = [], []
    for gi, grp in enumerate(groups):
        sp = split_pts[gi]; ws = [w for _, w in grp]
        lw, rw = ws[:sp], ws[sp:]
        for k in range(len(lw)):
            s = lw[k]["start"]
            e = lw[k+1]["start"] if k < len(lw)-1 else ws[-1]["end"]
            eL.append((s, e, " ".join(w["text"] for w in lw[:k+1])))
        for k in range(len(rw)):
            s = rw[k]["start"]
            e = rw[k+1]["start"] if k < len(rw)-1 else rw[-1]["end"]
            eR.append((s, e, " ".join(w["text"] for w in rw[:k+1])))
    return eL, eR

def write_srt(entries, path):
    with open(path, "w", encoding="utf-8") as f:
        for i, (s, e, t) in enumerate(entries, 1):
            f.write(f"{i}\n{ms_to_tc(s)} --> {ms_to_tc(e)}\n{t}\n\n")

# ── Styled helpers ────────────────────────────────────────────────────────────
def btn(text, primary=False, small=False, danger=False):
    b = QPushButton(text)
    if danger:
        bg, hov = "#5c1a1a", "#7a2020"
    elif primary:
        bg, hov = "#378ADD", "#1a6ab5"
    else:
        bg, hov = "#3a3a3a", "#4a4a4a"
    pad = "6px 12px" if small else "8px 20px"
    fs  = "12" if small else "13"
    b.setStyleSheet(f"""
        QPushButton{{background:{bg};color:{TEXT};border:none;border-radius:6px;
                     padding:{pad};font-size:{fs}px;}}
        QPushButton:hover{{background:{hov};}}
        QPushButton:disabled{{background:#2a2a2a;color:#555;}}
    """)
    return b

def chip(text, bg, border, fg, bold=False, clickable=True):
    b = QPushButton(text)
    b.setStyleSheet(f"""
        QPushButton{{background:{bg};color:{fg};border:1.5px solid {border};
                     border-radius:6px;padding:5px 10px;font-size:13px;
                     font-weight:{'600' if bold else '400'};}}
        QPushButton:hover{{border-color:{fg};}}
    """)
    if clickable:
        b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b

def hint(text):
    l = QLabel(text)
    l.setWordWrap(True)
    l.setStyleSheet(f"color:{MUTED};font-size:12px;padding:8px 12px;background:#252525;border-radius:6px;")
    return l

def scroll_wrap(widget):
    sa = QScrollArea()
    sa.setWidget(widget)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.Shape.NoFrame)
    sa.setStyleSheet(f"background:{BG};")
    return sa

# ── Flow widget ───────────────────────────────────────────────────────────────
class FlowWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.setStyleSheet("background:transparent;")
        self._items = []

    def add(self, w):
        self._items.append(w)
        w.setParent(self)

    def showEvent(self, e): super().showEvent(e); self._reflow()
    def resizeEvent(self, e): super().resizeEvent(e); self._reflow()

    def _reflow(self):
        if not self._items: return
        x = y = 0; rh = 0; gap = 4; mw = max(self.width(), 1)
        for w in self._items:
            w.adjustSize()
            ww = w.sizeHint().width() + gap
            wh = w.sizeHint().height() + gap
            if x + ww > mw and x > 0:
                x = 0; y += rh; rh = 0
            w.move(x, y); w.show()
            x += ww; rh = max(rh, wh)
        self.setFixedHeight(y + rh)

# ── Page 1 — Load ─────────────────────────────────────────────────────────────
class LoadPage(QWidget):
    def __init__(self, on_load):
        super().__init__()
        self.on_load = on_load
        self.setStyleSheet(f"background:{BG};")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(60, 80, 60, 80)
        lay.setSpacing(20)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        t = QLabel("SRT Visual Editor")
        t.setStyleSheet(f"color:{TEXT};font-size:22px;font-weight:600;")
        lay.addWidget(t)

        s = QLabel("Group words into sentences, set the left/right split for each,\nthen export two progressive SRT files.")
        s.setWordWrap(True)
        s.setStyleSheet(f"color:{MUTED};font-size:13px;")
        lay.addWidget(s)

        lay.addSpacing(20)
        open_btn = btn("Open SRT file…", primary=True)
        open_btn.setFixedWidth(200)
        open_btn.clicked.connect(self.pick)
        lay.addWidget(open_btn)

        self.err = QLabel()
        self.err.setStyleSheet("color:#e05555;font-size:12px;")
        lay.addWidget(self.err)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open SRT", "", "SRT files (*.srt);;All (*)")
        if not path: return
        try:
            with open(path, encoding="utf-8-sig") as f:
                words = parse_srt(f.read())
            if not words:
                self.err.setText("No valid subtitles found."); return
            self.on_load(words, os.path.basename(path))
        except Exception as ex:
            self.err.setText(f"Error: {ex}")

# ── Page 2 — Sentence grouping  (with undo/redo) ──────────────────────────────
class SentencePage(QWidget):
    def __init__(self, on_next, on_back):
        super().__init__()
        self.on_next = on_next
        self.on_back = on_back
        self.words   = []
        self._breaks  = set()   # current state
        self._history = []      # undo stack  (list of frozensets)
        self._future  = []      # redo stack
        self.setStyleSheet(f"background:{BG};")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(12)

        # Header row
        hdr = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet(f"color:{TEXT};font-size:15px;font-weight:600;")
        hdr.addWidget(self.title)
        hdr.addStretch()

        self.undo_btn = btn("↩ Undo", small=True)
        self.undo_btn.clicked.connect(self.undo)
        self.undo_btn.setDisabled(True)

        self.redo_btn = btn("↪ Redo", small=True)
        self.redo_btn.clicked.connect(self.redo)
        self.redo_btn.setDisabled(True)

        reset_btn = btn("Reset auto", small=True)
        reset_btn.clicked.connect(self.reset)
        back_btn  = btn("← Back", small=True)
        back_btn.clicked.connect(on_back)

        for b in [self.undo_btn, self.redo_btn, reset_btn, back_btn]:
            hdr.addWidget(b)
        outer.addLayout(hdr)

        # Keyboard shortcuts
        QShortcut(QKeySequence("Ctrl+Z"), self).activated.connect(self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self).activated.connect(self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self).activated.connect(self.redo)

        outer.addWidget(hint(
            "Click a word to add/remove a sentence break before it (blue = new sentence).  "
            "Ctrl+Z to undo · Ctrl+Y to redo."
        ))

        self.scroll_w = QWidget()
        self.scroll_w.setStyleSheet(f"background:{BG};")
        self.scroll_l = QVBoxLayout(self.scroll_w)
        self.scroll_l.setContentsMargins(0, 0, 0, 0)
        self.scroll_l.setSpacing(10)
        outer.addWidget(scroll_wrap(self.scroll_w))

        # Footer
        foot = QHBoxLayout()
        self.stat_lbl = QLabel()
        self.stat_lbl.setStyleSheet(f"color:{MUTED};font-size:12px;")
        foot.addWidget(self.stat_lbl)
        foot.addStretch()
        next_btn = btn("Next: set split points  →", primary=True)
        next_btn.clicked.connect(self._go_next)
        foot.addWidget(next_btn)
        outer.addLayout(foot)

    def load(self, words, filename):
        self.words = words
        self._breaks  = auto_sent_breaks(words)
        self._history = []
        self._future  = []
        self.title.setText(f"Step 1 — Group sentences  ·  {filename}  ·  {len(words)} words")
        self._refresh()

    def _push(self, prev_breaks):
        self._history.append(frozenset(prev_breaks))
        self._future.clear()
        self._update_btns()

    def _update_btns(self):
        self.undo_btn.setDisabled(not self._history)
        self.redo_btn.setDisabled(not self._future)

    def undo(self):
        if not self._history: return
        self._future.append(frozenset(self._breaks))
        self._breaks = set(self._history.pop())
        self._update_btns()
        self._refresh()

    def redo(self):
        if not self._future: return
        self._history.append(frozenset(self._breaks))
        self._breaks = set(self._future.pop())
        self._update_btns()
        self._refresh()

    def toggle(self, wi):
        if wi == 0: return
        self._push(self._breaks)
        if wi in self._breaks: self._breaks.discard(wi)
        else: self._breaks.add(wi)
        self._refresh()

    def reset(self):
        self._push(self._breaks)
        self._breaks = auto_sent_breaks(self.words)
        self._refresh()

    def _refresh(self):
        while self.scroll_l.count():
            item = self.scroll_l.takeAt(0)
            if item.widget(): item.widget().deleteLater()

        groups = make_groups(self.words, self._breaks)
        self.stat_lbl.setText(f"{len(groups)} sentence{'s' if len(groups)!=1 else ''}")

        for gi, grp in enumerate(groups):
            card = QWidget()
            card.setStyleSheet(f"background:{SURFACE};border-radius:8px;")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(6)

            lbl = QLabel(f"Sentence {gi+1}  ·  {ms_to_tc(grp[0][1]['start'])} → {ms_to_tc(grp[-1][1]['end'])}")
            lbl.setStyleSheet(f"color:{MUTED};font-size:11px;font-family:monospace;")
            cl.addWidget(lbl)

            flow = FlowWidget()
            for pos, (wi, w) in enumerate(grp):
                is_first = pos == 0
                is_break = wi in self._breaks and wi > 0
                if is_first:   bg, brd, fg = CHIP_FIRST
                elif is_break: bg, brd, fg = CHIP_BREAK
                else:          bg, brd, fg = CHIP_DEFAULT
                c = chip(w["text"], bg, brd, fg, clickable=not is_first)
                if not is_first:
                    c.clicked.connect(lambda _, i=wi: self.toggle(i))
                else:
                    c.setCursor(Qt.CursorShape.ArrowCursor)
                flow.add(c)
            cl.addWidget(flow)
            self.scroll_l.addWidget(card)

        self.scroll_l.addStretch()

    def _go_next(self):
        self.on_next(make_groups(self.words, self._breaks))

# ── Page 3 — Split points  (with undo/redo) ───────────────────────────────────
class SplitPage(QWidget):
    def __init__(self, on_next, on_back):
        super().__init__()
        self.on_next   = on_next
        self.on_back   = on_back
        self.groups    = []
        self._splits   = []
        self._history  = []
        self._future   = []
        self.setStyleSheet(f"background:{BG};")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(12)

        hdr = QHBoxLayout()
        title = QLabel("Step 2 — Set left / right split per sentence")
        title.setStyleSheet(f"color:{TEXT};font-size:15px;font-weight:600;")
        hdr.addWidget(title)
        hdr.addStretch()

        self.undo_btn = btn("↩ Undo", small=True)
        self.undo_btn.clicked.connect(self.undo)
        self.undo_btn.setDisabled(True)

        self.redo_btn = btn("↪ Redo", small=True)
        self.redo_btn.clicked.connect(self.redo)
        self.redo_btn.setDisabled(True)

        reset_btn = btn("Reset auto", small=True)
        reset_btn.clicked.connect(self.reset)
        back_btn  = btn("← Back", small=True)
        back_btn.clicked.connect(on_back)

        for b in [self.undo_btn, self.redo_btn, reset_btn, back_btn]:
            hdr.addWidget(b)
        outer.addLayout(hdr)

        QShortcut(QKeySequence("Ctrl+Z"), self).activated.connect(self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self).activated.connect(self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self).activated.connect(self.redo)

        outer.addWidget(hint(
            "Click the first word of the RIGHT half.  "
            "Orange = left file  ·  Green = right file.  "
            "Ctrl+Z to undo · Ctrl+Y to redo."
        ))

        self.scroll_w = QWidget()
        self.scroll_w.setStyleSheet(f"background:{BG};")
        self.scroll_l = QVBoxLayout(self.scroll_w)
        self.scroll_l.setContentsMargins(0, 0, 0, 0)
        self.scroll_l.setSpacing(10)
        outer.addWidget(scroll_wrap(self.scroll_w))

        foot = QHBoxLayout()
        foot.addStretch()
        gen_btn = btn("Generate both SRT files  →", primary=True)
        gen_btn.clicked.connect(self._go_next)
        foot.addWidget(gen_btn)
        outer.addLayout(foot)

    def load(self, groups):
        self.groups   = groups
        self._splits  = [auto_split_pt([w for _, w in g]) for g in groups]
        self._history = []
        self._future  = []
        self._update_btns()
        self._refresh()

    def _push(self, prev):
        self._history.append(list(prev))
        self._future.clear()
        self._update_btns()

    def _update_btns(self):
        self.undo_btn.setDisabled(not self._history)
        self.redo_btn.setDisabled(not self._future)

    def undo(self):
        if not self._history: return
        self._future.append(list(self._splits))
        self._splits = self._history.pop()
        self._update_btns(); self._refresh()

    def redo(self):
        if not self._future: return
        self._history.append(list(self._splits))
        self._splits = self._future.pop()
        self._update_btns(); self._refresh()

    def set_split(self, gi, pos):
        if pos == 0: return
        self._push(self._splits)
        self._splits[gi] = pos
        self._refresh()

    def reset(self):
        self._push(self._splits)
        self._splits = [auto_split_pt([w for _, w in g]) for g in self.groups]
        self._refresh()

    def _refresh(self):
        while self.scroll_l.count():
            item = self.scroll_l.takeAt(0)
            if item.widget(): item.widget().deleteLater()

        for gi, grp in enumerate(self.groups):
            sp  = self._splits[gi]
            ws  = [w for _, w in grp]
            lft = " ".join(w["text"] for w in ws[:sp])
            rgt = " ".join(w["text"] for w in ws[sp:])

            card = QWidget()
            card.setStyleSheet(f"background:{SURFACE};border-radius:8px;")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(6)

            lbl = QLabel(f"Sentence {gi+1}  ·  {ms_to_tc(grp[0][1]['start'])} → {ms_to_tc(grp[-1][1]['end'])}")
            lbl.setStyleSheet(f"color:{MUTED};font-size:11px;font-family:monospace;")
            cl.addWidget(lbl)

            prev_lbl = QLabel(f"◀  {lft}   |   {rgt}  ▶")
            prev_lbl.setStyleSheet(f"color:{TEXT};font-size:12px;")
            prev_lbl.setWordWrap(True)
            cl.addWidget(prev_lbl)

            flow = FlowWidget()
            for pos, (wi, w) in enumerate(grp):
                is_first   = pos == 0
                is_splitpt = pos == sp
                is_left    = pos < sp
                if is_first or (is_left and not is_splitpt):
                    bg, brd, fg = CHIP_LEFT
                elif is_splitpt:
                    bg, brd, fg = CHIP_SPLIT
                else:
                    bg, brd, fg = CHIP_RIGHT
                c = chip(w["text"], bg, brd, fg, bold=is_splitpt, clickable=not is_first)
                if pos > 0:
                    c.clicked.connect(lambda _, g=gi, p=pos: self.set_split(g, p))
                else:
                    c.setCursor(Qt.CursorShape.ArrowCursor)
                flow.add(c)
            cl.addWidget(flow)
            self.scroll_l.addWidget(card)

        self.scroll_l.addStretch()

    def _go_next(self):
        self.on_next(self.groups, self._splits)

# ── Page 4 — Output ───────────────────────────────────────────────────────────
class OutputPage(QWidget):
    def __init__(self, on_back, on_restart):
        super().__init__()
        self.eL = self.eR = []
        self.setStyleSheet(f"background:{BG};")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(60, 60, 60, 60)
        outer.setSpacing(20)
        outer.setAlignment(Qt.AlignmentFlag.AlignTop)

        t = QLabel("Done!")
        t.setStyleSheet(f"color:{TEXT};font-size:22px;font-weight:600;")
        outer.addWidget(t)

        self.info = QLabel()
        self.info.setStyleSheet(f"color:{MUTED};font-size:13px;")
        outer.addWidget(self.info)

        outer.addSpacing(10)
        row = QHBoxLayout()
        self.bl = btn("  Save  _left.srt", primary=True)
        self.bl.setFixedWidth(200)
        self.bl.clicked.connect(self.save_l)
        self.br = btn("  Save  _right.srt", primary=True)
        self.br.setFixedWidth(200)
        self.br.clicked.connect(self.save_r)
        row.addWidget(self.bl); row.addWidget(self.br); row.addStretch()
        outer.addLayout(row)

        self.status = QLabel()
        self.status.setStyleSheet("color:#5fd4a8;font-size:12px;")
        outer.addWidget(self.status)

        outer.addSpacing(20)
        bot = QHBoxLayout()
        b1 = btn("← Edit splits", small=True); b1.clicked.connect(on_back)
        b2 = btn("Start over",    small=True); b2.clicked.connect(on_restart)
        bot.addWidget(b1); bot.addWidget(b2); bot.addStretch()
        outer.addLayout(bot)

        outer.addSpacing(10)
        pl = QLabel("PREVIEW — SENTENCE 1")
        pl.setStyleSheet(f"color:{MUTED};font-size:11px;font-weight:600;letter-spacing:1px;")
        outer.addWidget(pl)

        prev_row = QHBoxLayout()
        self.pL = QLabel(); self.pR = QLabel()
        for lbl in (self.pL, self.pR):
            lbl.setStyleSheet(f"color:{MUTED};font-size:11px;font-family:monospace;"
                              f"padding:10px;background:#252525;border-radius:6px;")
            lbl.setAlignment(Qt.AlignmentFlag.AlignTop)
            lbl.setWordWrap(True)
            prev_row.addWidget(lbl)
        outer.addLayout(prev_row)

    def load(self, groups, splits, name):
        self.eL, self.eR = build_entries(groups, splits)
        self.info.setText(f"{len(self.eL)} left entries  ·  {len(self.eR)} right entries  ·  {len(groups)} sentences  ·  {name}")
        self.status.setText("")
        grp = groups[0]; sp = splits[0]
        ws = [w for _, w in grp]; lw = ws[:sp]; rw = ws[sp:]
        self.pL.setText("LEFT FILE\n\n" + "\n".join(" ".join(w["text"] for w in lw[:k+1]) for k in range(len(lw))))
        self.pR.setText("RIGHT FILE\n\n" + "\n".join(" ".join(w["text"] for w in rw[:k+1]) for k in range(len(rw))))

    def save_l(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save left", "output_left.srt", "SRT (*.srt)")
        if p: write_srt(self.eL, p); self.status.setText(f"✔  Saved: {os.path.basename(p)}")

    def save_r(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save right", "output_right.srt", "SRT (*.srt)")
        if p: write_srt(self.eR, p); self.status.setText(f"✔  Saved: {os.path.basename(p)}")

# ── Main window ───────────────────────────────────────────────────────────────
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SRT Visual Editor")
        self.resize(920, 720)
        self.setStyleSheet(f"background:{BG};")
        self.words = []; self.filename = ""

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.p_load   = LoadPage(self.on_loaded)
        self.p_sents  = SentencePage(self.on_sents_done, lambda: self.stack.setCurrentWidget(self.p_load))
        self.p_splits = SplitPage(self.on_splits_done,  lambda: self.stack.setCurrentWidget(self.p_sents))
        self.p_output = OutputPage(lambda: self.stack.setCurrentWidget(self.p_splits), self.restart)

        for p in (self.p_load, self.p_sents, self.p_splits, self.p_output):
            self.stack.addWidget(p)

    def on_loaded(self, words, filename):
        self.words = words; self.filename = filename
        self.p_sents.load(words, filename)
        self.stack.setCurrentWidget(self.p_sents)

    def on_sents_done(self, groups):
        self.groups = groups
        self.p_splits.load(groups)
        self.stack.setCurrentWidget(self.p_splits)

    def on_splits_done(self, groups, splits):
        self.p_output.load(groups, splits, self.filename)
        self.stack.setCurrentWidget(self.p_output)

    def restart(self):
        self.words = []; self.filename = ""
        self.stack.setCurrentWidget(self.p_load)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())