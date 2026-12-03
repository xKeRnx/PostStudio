# -*- coding: utf-8 -*-
"Colors, fonts, and reusable Tkinter components for PostStudio."

import tkinter as tk
from tkinter import ttk
import tkinter.font as tkfont

# --------------------------------------------------------------- Palette
BLUE = "#29376B"
BLUE_DARK = "#1C264B"
BLUE_SOFT = "#E9EDF8"
MINT = "#65E4C0"
HEADER_TEXT = "#D2DCF5"
RED = "#B52B45"
RED_SOFT = "#FDEBF0"
AMBER_SOFT = "#FFF3DF"
GREY = "#404B63"
GREY_MUTED = "#5E6A82"
WHITE = "#FFFFFF"
CANVAS = "#F1F4FA"
BORDER = "#D8DFEC"
OK_GREEN = "#1E7B45"

HEAD_CANDIDATES = ("Segoe UI Semibold", "Segoe UI", "TkHeadingFont")
BODY_CANDIDATES = ("Segoe UI", "Tahoma")
MONO_CANDIDATES = ("Cascadia Mono", "Consolas", "Courier New")


def _pick(root, candidates):
    have = set(tkfont.families(root))
    for c in candidates:
        if c in have:
            return c
    return candidates[-1]


class Theme:
    "Set fonts and provide shared UI components."

    def __init__(self, root):
        self.root = root
        self.head = _pick(root, HEAD_CANDIDATES)
        self.body = _pick(root, BODY_CANDIDATES)
        self.mono = _pick(root, MONO_CANDIDATES)
        self.f_title = (self.head, 19)
        self.f_sub = (self.head, 10)
        self.f_section = (self.head, 10)
        self.f_button = (self.head, 11)
        self.f_label = (self.body, 9)
        self.f_small = (self.body, 8)
        self.f_mono = (self.mono, 9)
        self._styles()

    # ---------------------------------------------------------- ttk
    def _styles(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        self.root.configure(bg=CANVAS)

        st.configure(".", background=CANVAS, foreground=GREY, font=self.f_label,
                     borderwidth=0, focuscolor=BLUE)
        st.configure("TFrame", background=CANVAS)
        st.configure("White.TFrame", background=WHITE)
        st.configure("Card.TFrame", background=WHITE, relief="solid", borderwidth=1)
        st.configure("Head.TFrame", background=BLUE)
        st.configure("TLabel", background=CANVAS, foreground=GREY, font=self.f_label)
        st.configure("Section.TLabel", background=CANVAS, foreground=BLUE,
                     font=self.f_section)
        st.configure("Field.TLabel", background=WHITE, foreground="#333333",
                     font=(self.body, 9))
        st.configure("FieldReq.TLabel", background=WHITE, foreground=BLUE,
                     font=(self.body, 9, "bold"))
        st.configure("Meta.TLabel", background=WHITE, foreground=GREY_MUTED,
                     font=self.f_small)
        st.configure("Desc.TLabel", background=WHITE, foreground=GREY,
                     font=self.f_small)
        st.configure("Status.TLabel", background=CANVAS, foreground=GREY,
                     font=(self.head, 11))

        # Labeled frames
        st.configure("TLabelframe", background=WHITE, bordercolor=BORDER,
                     borderwidth=1, relief="solid")
        st.configure("TLabelframe.Label", background=WHITE, foreground=BLUE,
                     font=self.f_section)

        # Buttons
        st.configure("TButton", background=WHITE, foreground=BLUE, font=self.f_button,
                     bordercolor=BLUE, borderwidth=1, relief="solid",
                     padding=(12, 5), anchor="center")
        st.map("TButton",
               background=[("pressed", BLUE_DARK), ("active", BLUE_SOFT)],
               foreground=[("pressed", WHITE)],
               bordercolor=[("active", BLUE)])
        st.configure("Accent.TButton", background=BLUE, foreground=WHITE,
                     bordercolor=BLUE)
        st.map("Accent.TButton",
               background=[("pressed", BLUE_DARK), ("active", BLUE_DARK)],
               foreground=[("disabled", BLUE_SOFT)])
        st.configure("Danger.TButton", background=WHITE, foreground=RED,
                     bordercolor=RED)
        st.map("Danger.TButton",
               background=[("pressed", RED), ("active", RED_SOFT)],
               foreground=[("pressed", WHITE)])
        st.configure("Ghost.TButton", background=CANVAS, foreground=GREY,
                     bordercolor=BORDER)
        st.map("Ghost.TButton", background=[("active", WHITE)],
               foreground=[("active", BLUE)], bordercolor=[("active", BLUE)])

        # Form controls
        for s in ("TEntry", "TCombobox", "TSpinbox"):
            st.configure(s, fieldbackground=WHITE, background=WHITE, foreground="#1A1A1A",
                         bordercolor=BORDER, lightcolor=WHITE, darkcolor=WHITE,
                         borderwidth=1, relief="solid", arrowcolor=BLUE,
                         insertcolor=BLUE, padding=(5, 4))
            st.map(s, bordercolor=[("focus", BLUE), ("hover", BLUE)],
                   fieldbackground=[("readonly", WHITE), ("disabled", CANVAS)])
        st.configure("TCheckbutton", background=WHITE, foreground=GREY,
                     font=self.f_label, indicatorcolor=WHITE, indicatorrelief="solid",
                     indicatormargin=(0, 0, 6, 0), indicatorsize=12,
                     bordercolor=BORDER, lightcolor=WHITE, darkcolor=WHITE,
                     upperbordercolor=BORDER, lowerbordercolor=BORDER,
                     focuscolor=WHITE, padding=(0, 2))
        st.map("TCheckbutton",
               indicatorcolor=[("selected", BLUE), ("active", BLUE_SOFT)],
               bordercolor=[("selected", BLUE), ("active", BLUE)],
               upperbordercolor=[("selected", BLUE)], lowerbordercolor=[("selected", BLUE)],
               foreground=[("active", BLUE)])
        st.configure("TRadiobutton", background=WHITE, foreground=GREY,
                     font=self.f_label, indicatorcolor=WHITE)
        st.map("TRadiobutton", indicatorcolor=[("selected", BLUE)])

        # Use toggle buttons for persistent on/off states.
        st.layout("Toggle.TCheckbutton", st.layout("Toolbutton"))
        st.configure("Toggle.TCheckbutton", background=WHITE, foreground=GREY_MUTED,
                     bordercolor=BORDER, borderwidth=1, relief="solid",
                     font=self.f_label, padding=(9, 3), anchor="center")
        st.map("Toggle.TCheckbutton",
               background=[("selected", BLUE), ("active", BLUE_SOFT)],
               foreground=[("selected", WHITE), ("active", BLUE)],
               bordercolor=[("selected", BLUE), ("active", BLUE)])

        # Tabs
        st.configure("TNotebook", background=CANVAS, borderwidth=0, tabmargins=(0, 0, 0, 0))
        st.configure("TNotebook.Tab", background=CANVAS, foreground=GREY_MUTED,
                     font=self.f_section, padding=(18, 7), borderwidth=0)
        st.map("TNotebook.Tab",
               background=[("selected", WHITE)],
               foreground=[("selected", BLUE), ("active", BLUE)],
               expand=[("selected", (0, 0, 0, 0))])

        # Tables
        st.configure("Treeview", background=WHITE, fieldbackground=WHITE,
                     foreground="#1A1A1A", bordercolor=BORDER, borderwidth=1,
                     relief="solid", rowheight=23, font=self.f_label)
        st.configure("Treeview.Heading", background=CANVAS, foreground=BLUE,
                     font=self.f_section, relief="flat", padding=(6, 5),
                     bordercolor=BORDER)
        st.map("Treeview.Heading", background=[("active", BLUE_SOFT)])
        st.map("Treeview", background=[("selected", BLUE)],
               foreground=[("selected", WHITE)])

        # Scrollbars and separators
        st.configure("Vertical.TScrollbar", background=CANVAS, troughcolor=CANVAS,
                     bordercolor=CANVAS, arrowcolor=GREY, gripcount=0, width=11)
        st.configure("Horizontal.TScrollbar", background=CANVAS, troughcolor=CANVAS,
                     bordercolor=CANVAS, arrowcolor=GREY, gripcount=0)
        for s in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            st.map(s, background=[("active", GREY_MUTED), ("!active", "#C8C8C8")])
        st.configure("TPanedwindow", background=CANVAS)
        st.configure("Sash", sashthickness=6, gripcount=0, background=CANVAS)
        st.configure("TSeparator", background=BORDER)
        self.style = st

    # ---------------------------------------------------------- Components
    def header(self, parent, title, subtitle="", byline=""):
        "Render the header with an accent stripe and optional byline."
        bar = tk.Frame(parent, bg=BLUE, height=84 if subtitle else 66)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        inner = tk.Frame(bar, bg=BLUE)
        inner.pack(fill="both", expand=True, padx=18, pady=11)

        left = tk.Frame(inner, bg=BLUE)
        left.pack(side="left", fill="y")
        tk.Frame(left, bg=MINT, width=5).pack(side="left", fill="y", padx=(0, 12), pady=2)
        block = tk.Frame(left, bg=BLUE)
        block.pack(side="left", fill="y")
        tk.Label(block, text=title, bg=BLUE, fg=WHITE,
                 font=(self.head, 20)).pack(anchor="w")
        if subtitle:
            tk.Label(block, text=subtitle, bg=BLUE, fg=HEADER_TEXT,
                     font=(self.body, 8)).pack(anchor="w", pady=(3, 0))

        if byline:
            right = tk.Frame(inner, bg=BLUE)
            right.pack(side="right", fill="y")
            tk.Label(right, text=byline, bg=BLUE, fg=HEADER_TEXT,
                     font=(self.head, 11)).pack(anchor="e", side="bottom")
        tk.Frame(parent, bg=MINT, height=3).pack(fill="x")
        return bar

    def text(self, parent, mono=True, **kw):
        "Create a text field in the app theme."
        opts = dict(bg=WHITE, fg="#1A1A1A", insertbackground=BLUE,
                    selectbackground=BLUE_SOFT, selectforeground=BLUE,
                    relief="solid", borderwidth=1, highlightthickness=0,
                    padx=8, pady=6, font=self.f_mono if mono else (self.body, 9))
        opts.update(kw)
        return tk.Text(parent, **opts)

    def card(self, parent, title=None):
        "Create a white panel with an optional heading."
        outer = tk.Frame(parent, bg=BORDER)
        inner = tk.Frame(outer, bg=WHITE)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        if title:
            head = tk.Frame(inner, bg=WHITE)
            head.pack(fill="x", padx=10, pady=(8, 2))
            tk.Label(head, text=title.upper(), bg=WHITE, fg=BLUE,
                     font=self.f_section).pack(side="left")
            tk.Frame(inner, bg=CANVAS, height=1).pack(fill="x", padx=10)
        body = tk.Frame(inner, bg=WHITE)
        body.pack(fill="both", expand=True, padx=10, pady=8)
        return outer, body

    def tag_colors(self, tree):
        "Set row colors for checklist statuses and analysis severity levels."
        tree.tag_configure("REQUIRED", background=RED_SOFT, foreground="#8E1B16")
        tree.tag_configure("INVALID", background=AMBER_SOFT, foreground="#8A5A00")
        tree.tag_configure("NOTE", background=CANVAS, foreground=GREY)
        tree.tag_configure("OK", background=WHITE, foreground=OK_GREEN)
        tree.tag_configure("CRITICAL", background=RED_SOFT, foreground="#8E1B16")
        tree.tag_configure("HIGH", background="#FDEDEC", foreground="#A32920")
        tree.tag_configure("MEDIUM", background=AMBER_SOFT, foreground="#8A5A00")
        tree.tag_configure("LOW", background=WHITE, foreground=GREY)
        tree.tag_configure("INFO", background=WHITE, foreground=GREY_MUTED)


def apply(root):
    return Theme(root)
