"""
Painel de Campanhas - Spotify + MP3
-----------------------------------
Pausa o Spotify, toca os arquivos de áudio das pastas de campanha
e retoma o Spotify. Tudo configurável pela interface.

Dependência:  pip install pygame-ce
Rodar:        python painel_campanhas.py
"""
import ctypes
import json
import math
import os
import queue
import random
import sys
import threading
import time
import uuid
from ctypes import wintypes
from datetime import datetime, timedelta
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

try:
    import pygame
except ImportError:
    pygame = None

# Config e log ficam em %APPDATA%\PainelCampanhas (funciona instalado em qualquer pasta)
APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "PainelCampanhas")
os.makedirs(APP_DIR, exist_ok=True)
CONFIG_FILE = os.path.join(APP_DIR, "config_campanhas.json")
LOG_FILE = os.path.join(APP_DIR, "campanhas.log")
EXTENSOES = (".mp3", ".wav", ".ogg")

MODOS = {
    "todas": "Todas em sequência",
    "rodizio": "Uma por vez (rodízio)",
    "aleatoria": "Uma aleatória",
}

# Identidade visual (cores tiradas da logo do CIIR)
COR_CABECALHO = "#FFFFFF"
COR_TITULO = "#374151"
COR_TEXTO_CAB = "#575757"
CORES_FAIXA = ("#C70927", "#EA7C14", "#008ACF")   # vermelho, laranja, azul
ASSINATURA = "Dev: Alessandro TI"

CONFIG_PADRAO = {
    "campanhas": [],
    "volume": 100,
    "verificar_spotify": True,
    "alinhar_relogio": True,
    "usar_janela": False,
    "janela_inicio": "07:00",
    "janela_fim": "18:00",
    "iniciar_automatico": False,
    "esperar_musica": True,
    "espera_max_min": 8,
}

# ---------------------------------------------------------------- Windows ---
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


def tecla_play_pause():
    """Simula a tecla de mídia Play/Pause do Windows."""
    user32.keybd_event(0xB3, 0, 0, 0)
    user32.keybd_event(0xB3, 0, 2, 0)


def _titulos_spotify():
    """Títulos das janelas do Spotify (sem janelas auxiliares)."""
    titulos = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = kernel32.OpenProcess(0x1000, False, pid.value)
            if h:
                size = wintypes.DWORD(520)
                path = ctypes.create_unicode_buffer(520)
                if kernel32.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
                    if os.path.basename(path.value).lower() == "spotify.exe":
                        titulos.append(buf.value)
                kernel32.CloseHandle(h)
        return True

    user32.EnumWindows(enum_proc(cb), 0)
    ignorar = ("GDI+", "Default IME", "MSCTFIME")
    return [t for t in titulos if not t.startswith(ignorar)]


def spotify_tocando():
    """True = tocando, False = pausado, None = não encontrado."""
    candidatos = _titulos_spotify()
    if not candidatos:
        return None
    # Pausado: título "Spotify", "Spotify Free", "Spotify Premium"
    # Tocando: "Artista - Música" (ou "Advertisement")
    return any(not t.startswith("Spotify") for t in candidatos)


def spotify_faixa():
    """Título da faixa tocando agora, ou None se pausado/não encontrado."""
    for t in _titulos_spotify():
        if not t.startswith("Spotify"):
            return t
    return None


# ------------------------------------------------------------------ Utils ---
def listar_arquivos(pasta):
    try:
        return sorted(os.path.join(pasta, f) for f in os.listdir(pasta)
                      if f.lower().endswith(EXTENSOES))
    except OSError:
        return []


def parse_hora(txt):
    try:
        h, m = txt.strip().split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return None


def fmt_td(td):
    s = max(0, int(td.total_seconds()))
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ----------------------------------------------------------------- Dialog ---
class DialogCampanha(tk.Toplevel):
    def __init__(self, master, titulo, camp=None):
        super().__init__(master)
        self.title(titulo)
        self.resizable(False, False)
        self.transient(master)
        self.resultado = None
        camp = camp or {"nome": "", "pasta": "", "intervalo_min": 60,
                        "modo": "todas", "ativa": True}

        self.v_nome = tk.StringVar(value=camp["nome"])
        self.v_pasta = tk.StringVar(value=camp["pasta"])
        self.v_int = tk.StringVar(value=str(camp["intervalo_min"]))
        self.v_modo = tk.StringVar(value=MODOS.get(camp["modo"], MODOS["todas"]))
        self.v_ativa = tk.BooleanVar(value=camp.get("ativa", True))

        f = ttk.Frame(self, padding=16)
        f.grid()
        ttk.Label(f, text="Nome da campanha").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=self.v_nome, width=45).grid(row=0, column=1, columnspan=2, pady=4)

        ttk.Label(f, text="Pasta dos áudios").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=self.v_pasta, width=45).grid(row=1, column=1, pady=4)
        ttk.Button(f, text="Procurar...", command=self.procurar).grid(row=1, column=2, padx=(6, 0))

        ttk.Label(f, text="Repetir a cada (minutos)").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Spinbox(f, from_=1, to=1440, textvariable=self.v_int, width=8).grid(row=2, column=1, sticky="w", pady=4)

        ttk.Label(f, text="Modo de reprodução").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self.v_modo, values=list(MODOS.values()),
                     state="readonly", width=30).grid(row=3, column=1, sticky="w", pady=4)

        ttk.Checkbutton(f, text="Campanha ativa", variable=self.v_ativa).grid(
            row=4, column=1, sticky="w", pady=4)

        b = ttk.Frame(f)
        b.grid(row=5, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(b, text="Salvar", command=self.salvar).pack(side="right")

        self.grab_set()
        self.update_idletasks()
        x = master.winfo_rootx() + 80
        y = master.winfo_rooty() + 80
        self.geometry(f"+{x}+{y}")

    def procurar(self):
        p = filedialog.askdirectory(parent=self, title="Escolha a pasta")
        if p:
            self.v_pasta.set(os.path.normpath(p))

    def salvar(self):
        nome = self.v_nome.get().strip()
        pasta = self.v_pasta.get().strip()
        if not nome:
            messagebox.showwarning("Atenção", "Informe um nome.", parent=self)
            return
        if not os.path.isdir(pasta):
            messagebox.showwarning("Atenção", "A pasta não existe.", parent=self)
            return
        try:
            iv = int(self.v_int.get())
            if iv < 1:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Atenção", "Intervalo inválido (mínimo 1 minuto).", parent=self)
            return
        modo = next(k for k, v in MODOS.items() if v == self.v_modo.get())
        self.resultado = {"nome": nome, "pasta": pasta, "intervalo_min": iv,
                          "modo": modo, "ativa": self.v_ativa.get()}
        self.destroy()


# -------------------------------------------------------------------- App ---
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Painel de Campanhas - Spotify")
        self.geometry("1000x720")
        self.minsize(900, 620)

        self.cfg = self.carregar()
        self.fila_log = queue.Queue()
        self.rodando = False
        self.tocando = False
        self.esperando = False
        self.stop_evt = threading.Event()
        self.thread = None
        self.proxima = {}          # id -> datetime
        self.tocando_nomes = ""
        self.contador = 0

        self.estilo()
        self.montar_ui()
        self.refresh_tree()

        self.protocol("WM_DELETE_WINDOW", self.fechar)
        if pygame is None:
            messagebox.showerror(
                "pygame não encontrado",
                "Instale com:\n\npip install pygame-ce\n\nSem isso não é possível tocar os áudios.")
        self.log("Painel iniciado.")
        if self.erro_logo:
            self.log(f"Logo não carregada (o bloco LOGO_CIIR_B64 está corrompido?): {self.erro_logo}")
        if self.cfg.get("iniciar_automatico"):
            self.after(500, self.iniciar)
        self.after(1000, self.tick)

    # ---------------------------------------------------------- config ---
    def carregar(self):
        cfg = dict(CONFIG_PADRAO)
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
        for c in cfg["campanhas"]:
            c.setdefault("id", uuid.uuid4().hex)
            c.setdefault("rodizio_idx", 0)
        return cfg

    def salvar(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.log(f"Erro ao salvar configuração: {e}")

    def log(self, msg):
        linha = f"[{datetime.now():%d/%m %H:%M:%S}] {msg}"
        self.fila_log.put(linha)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(linha + "\n")
        except Exception:
            pass

    # -------------------------------------------------------------- UI ---
    def estilo(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        self.configure(bg="#f3f4f6")
        s.configure(".", font=("Segoe UI", 10), background="#f3f4f6")
        s.configure("TFrame", background="#f3f4f6")
        s.configure("Card.TLabelframe", background="#f3f4f6")
        s.configure("Card.TLabelframe.Label", font=("Segoe UI", 10, "bold"), background="#f3f4f6")
        s.configure("TLabel", background="#f3f4f6")
        s.configure("TCheckbutton", background="#f3f4f6")
        s.configure("Treeview", rowheight=28, font=("Segoe UI", 10))
        s.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))
        s.configure("Verde.TButton", background="#16a34a", foreground="white", font=("Segoe UI", 10, "bold"))
        s.map("Verde.TButton", background=[("active", "#15803d"), ("disabled", "#9ca3af")])
        s.configure("Vermelho.TButton", background="#dc2626", foreground="white", font=("Segoe UI", 10, "bold"))
        s.map("Vermelho.TButton", background=[("active", "#b91c1c"), ("disabled", "#9ca3af")])

    def montar_ui(self):
        # Cabeçalho / status
        topo = tk.Frame(self, bg=COR_CABECALHO, padx=20, pady=10)
        topo.pack(fill="x")
        topo.columnconfigure(2, weight=1)
        tk.Label(topo, text="Painel de Campanhas", bg=COR_CABECALHO, fg=COR_TITULO,
                 font=("Segoe UI", 16, "bold")).grid(row=0, column=0, sticky="w")
        self.lbl_status = tk.Label(topo, text="PARADO", bg="#6b7280", fg="white",
                                   font=("Segoe UI", 11, "bold"), padx=12, pady=3)
        self.lbl_status.grid(row=0, column=1, padx=16)
        self.lbl_info = tk.Label(topo, text="", bg=COR_CABECALHO, fg=COR_TEXTO_CAB, font=("Segoe UI", 10))
        self.lbl_info.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # Logo do CIIR + assinatura, à direita
        marca = tk.Frame(topo, bg=COR_CABECALHO)
        marca.grid(row=0, column=3, rowspan=2, sticky="e")
        self.erro_logo = None
        try:
            self.img_logo = tk.PhotoImage(data="".join(LOGO_CIIR_B64.split()))
            tk.Label(marca, image=self.img_logo, bg=COR_CABECALHO).pack(anchor="e")
        except tk.TclError as e:
            self.erro_logo = str(e)
        tk.Label(marca, text=ASSINATURA, bg=COR_CABECALHO, fg=COR_TEXTO_CAB,
                 font=("Segoe UI", 9, "italic")).pack(anchor="e", pady=(2, 0))

        # Faixa colorida com as cores da logo
        faixa = tk.Frame(self)
        faixa.pack(fill="x")
        for cor in CORES_FAIXA:
            tk.Frame(faixa, bg=cor, height=5).pack(side="left", fill="x", expand=True)

        # Botões de controle
        ctl = ttk.Frame(self, padding=(20, 12, 20, 4))
        ctl.pack(fill="x")
        self.btn_iniciar = ttk.Button(ctl, text="▶  Iniciar agendador", style="Verde.TButton", command=self.iniciar)
        self.btn_iniciar.pack(side="left")
        self.btn_parar = ttk.Button(ctl, text="■  Parar agendador", style="Vermelho.TButton",
                                    command=self.parar, state="disabled")
        self.btn_parar.pack(side="left", padx=8)
        ttk.Button(ctl, text="Tocar agora (selecionadas)", command=self.tocar_agora).pack(side="left", padx=(24, 0))
        self.btn_interromper = ttk.Button(ctl, text="⏹ Interromper áudio", command=self.interromper, state="disabled")
        self.btn_interromper.pack(side="left", padx=8)

        # Campanhas
        card = ttk.LabelFrame(self, text="Campanhas", style="Card.TLabelframe", padding=10)
        card.pack(fill="both", expand=True, padx=20, pady=8)

        cols = ("ativa", "nome", "pasta", "intervalo", "modo", "arquivos", "proxima")
        self.tree = ttk.Treeview(card, columns=cols, show="headings", height=7, selectmode="extended")
        for c, t, w, a in [("ativa", "Ativa", 50, "center"), ("nome", "Nome", 120, "w"),
                           ("pasta", "Pasta", 170, "w"), ("intervalo", "A cada", 70, "center"),
                           ("modo", "Modo", 145, "w"), ("arquivos", "Áudios", 55, "center"),
                           ("proxima", "Próxima execução", 125, "center")]:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a)
        bt = ttk.Frame(card, padding=(10, 0, 0, 0))
        bt.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.editar())
        sb = ttk.Scrollbar(card, command=self.tree.yview)
        sb.pack(side="left", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        for txt, cmd in [("Adicionar", self.adicionar), ("Editar", self.editar),
                         ("Ativar / Desativar", self.alternar), ("Remover", self.remover),
                         ("Abrir pasta", self.abrir_pasta)]:
            ttk.Button(bt, text=txt, command=cmd, width=18).pack(pady=3)

        # Configurações gerais
        g = ttk.LabelFrame(self, text="Configurações gerais", style="Card.TLabelframe", padding=10)
        g.pack(fill="x", padx=20, pady=4)

        self.v_vol = tk.IntVar(value=self.cfg["volume"])
        self.v_spot = tk.BooleanVar(value=self.cfg["verificar_spotify"])
        self.v_alinhar = tk.BooleanVar(value=self.cfg["alinhar_relogio"])
        self.v_janela = tk.BooleanVar(value=self.cfg["usar_janela"])
        self.v_ini = tk.StringVar(value=self.cfg["janela_inicio"])
        self.v_fim = tk.StringVar(value=self.cfg["janela_fim"])
        self.v_auto = tk.BooleanVar(value=self.cfg["iniciar_automatico"])
        self.v_esperar = tk.BooleanVar(value=self.cfg["esperar_musica"])
        self.v_espmax = tk.StringVar(value=str(self.cfg["espera_max_min"]))

        ttk.Label(g, text="Volume das campanhas").grid(row=0, column=0, sticky="w")
        ttk.Scale(g, from_=0, to=100, variable=self.v_vol, length=200,
                  command=lambda v: self.mudou()).grid(row=0, column=1, padx=8)
        self.lbl_vol = ttk.Label(g, text="100%", width=5)
        self.lbl_vol.grid(row=0, column=2, sticky="w")

        ttk.Checkbutton(g, text="Só pausar o Spotify se ele estiver tocando",
                        variable=self.v_spot, command=self.mudou).grid(row=0, column=3, padx=(24, 0), sticky="w")
        ttk.Checkbutton(g, text="Alinhar com o relógio (ex: 14:00, 15:00...)",
                        variable=self.v_alinhar, command=self.mudou_alinhar).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Checkbutton(g, text="Iniciar agendador ao abrir o painel",
                        variable=self.v_auto, command=self.mudou).grid(row=1, column=3, padx=(24, 0), sticky="w", pady=(6, 0))

        jf = ttk.Frame(g)
        jf.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Checkbutton(jf, text="Só tocar entre", variable=self.v_janela, command=self.mudou).pack(side="left")
        ttk.Entry(jf, textvariable=self.v_ini, width=6).pack(side="left", padx=4)
        ttk.Label(jf, text="e").pack(side="left")
        ttk.Entry(jf, textvariable=self.v_fim, width=6).pack(side="left", padx=4)
        ttk.Label(jf, text="(formato HH:MM)").pack(side="left", padx=4)
        self.v_ini.trace_add("write", lambda *a: self.mudou())
        self.v_fim.trace_add("write", lambda *a: self.mudou())

        ef = ttk.Frame(g)
        ef.grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Checkbutton(ef, text="Esperar a música atual do Spotify terminar antes de tocar a campanha",
                        variable=self.v_esperar, command=self.mudou).pack(side="left")
        ttk.Label(ef, text="  Espera máxima (min):").pack(side="left")
        ttk.Spinbox(ef, from_=1, to=60, textvariable=self.v_espmax, width=4,
                    command=self.mudou).pack(side="left", padx=4)
        self.v_espmax.trace_add("write", lambda *a: self.mudou())

        # Log
        lg = ttk.LabelFrame(self, text="Registro", style="Card.TLabelframe", padding=8)
        lg.pack(fill="both", expand=True, padx=20, pady=(4, 16))
        self.txt = scrolledtext.ScrolledText(lg, height=8, state="disabled", font=("Consolas", 9),
                                             bg="#111827", fg="#e5e7eb", relief="flat")
        self.txt.pack(fill="both", expand=True)
        self.mudou(salvar=False)

    def mudou(self, salvar=True):
        self.lbl_vol.config(text=f"{self.v_vol.get()}%")
        self.cfg["volume"] = int(self.v_vol.get())
        self.cfg["verificar_spotify"] = self.v_spot.get()
        self.cfg["alinhar_relogio"] = self.v_alinhar.get()
        self.cfg["usar_janela"] = self.v_janela.get()
        self.cfg["janela_inicio"] = self.v_ini.get()
        self.cfg["janela_fim"] = self.v_fim.get()
        self.cfg["iniciar_automatico"] = self.v_auto.get()
        self.cfg["esperar_musica"] = self.v_esperar.get()
        try:
            self.cfg["espera_max_min"] = max(1, int(self.v_espmax.get()))
        except ValueError:
            pass
        if salvar:
            self.salvar()

    def mudou_alinhar(self):
        self.mudou()
        self.proxima.clear()   # recalcula

    # ------------------------------------------------------- campanhas ---
    def refresh_tree(self):
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for c in self.cfg["campanhas"]:
            n = len(listar_arquivos(c["pasta"]))
            self.tree.insert("", "end", iid=c["id"], values=(
                "✔" if c["ativa"] else "—", c["nome"], c["pasta"],
                f'{c["intervalo_min"]} min', MODOS[c["modo"]], n, "-"))
        for i in sel:
            if self.tree.exists(i):
                self.tree.selection_add(i)

    def selecionadas(self):
        ids = self.tree.selection()
        return [c for c in self.cfg["campanhas"] if c["id"] in ids]

    def adicionar(self):
        d = DialogCampanha(self, "Nova campanha")
        self.wait_window(d)
        if d.resultado:
            d.resultado.update(id=uuid.uuid4().hex, rodizio_idx=0)
            self.cfg["campanhas"].append(d.resultado)
            self.salvar()
            self.refresh_tree()
            self.log(f'Campanha "{d.resultado["nome"]}" adicionada.')

    def editar(self):
        sel = self.selecionadas()
        if not sel:
            return
        c = sel[0]
        d = DialogCampanha(self, "Editar campanha", c)
        self.wait_window(d)
        if d.resultado:
            c.update(d.resultado)
            self.proxima.pop(c["id"], None)
            self.salvar()
            self.refresh_tree()
            self.log(f'Campanha "{c["nome"]}" atualizada.')

    def alternar(self):
        for c in self.selecionadas():
            c["ativa"] = not c["ativa"]
            self.proxima.pop(c["id"], None)
        self.salvar()
        self.refresh_tree()

    def remover(self):
        sel = self.selecionadas()
        if not sel:
            return
        if messagebox.askyesno("Remover", f"Remover {len(sel)} campanha(s)? Os arquivos não são apagados."):
            ids = {c["id"] for c in sel}
            self.cfg["campanhas"] = [c for c in self.cfg["campanhas"] if c["id"] not in ids]
            self.salvar()
            self.refresh_tree()

    def abrir_pasta(self):
        for c in self.selecionadas()[:1]:
            if os.path.isdir(c["pasta"]):
                os.startfile(c["pasta"])

    # ------------------------------------------------------ agendador ---
    def iniciar(self):
        if self.rodando:
            return
        self.rodando = True
        self.proxima.clear()
        self.btn_iniciar.config(state="disabled")
        self.btn_parar.config(state="normal")
        self.log("Agendador iniciado.")

    def parar(self):
        self.rodando = False
        self.proxima.clear()
        self.btn_iniciar.config(state="normal")
        self.btn_parar.config(state="disabled")
        self.log("Agendador parado.")

    def calc_proxima(self, c):
        agora = datetime.now()
        iv = max(1, int(c["intervalo_min"]))
        if self.cfg["alinhar_relogio"]:
            meia = agora.replace(hour=0, minute=0, second=0, microsecond=0)
            mins = (agora - meia).total_seconds() / 60
            k = math.floor(mins / iv) + 1
            return meia + timedelta(minutes=k * iv)
        return agora + timedelta(minutes=iv)

    def dentro_da_janela(self):
        if not self.cfg["usar_janela"]:
            return True
        ini, fim = parse_hora(self.cfg["janela_inicio"]), parse_hora(self.cfg["janela_fim"])
        if ini is None or fim is None:
            return True
        agora = datetime.now()
        m = agora.hour * 60 + agora.minute
        return ini <= m < fim if ini <= fim else (m >= ini or m < fim)

    def tick(self):
        # log
        try:
            while True:
                linha = self.fila_log.get_nowait()
                self.txt.config(state="normal")
                self.txt.insert("end", linha + "\n")
                self.txt.see("end")
                self.txt.config(state="disabled")
        except queue.Empty:
            pass

        agora = datetime.now()
        ativas = [c for c in self.cfg["campanhas"] if c["ativa"]]

        if self.rodando:
            for c in self.cfg["campanhas"]:
                if c["ativa"] and c["id"] not in self.proxima:
                    self.proxima[c["id"]] = self.calc_proxima(c)
                elif not c["ativa"]:
                    self.proxima.pop(c["id"], None)

            if not self.tocando:
                vencidas = [c for c in ativas if self.proxima.get(c["id"]) and agora >= self.proxima[c["id"]]]
                if vencidas:
                    for c in vencidas:
                        self.proxima[c["id"]] = self.calc_proxima(c)
                    if self.dentro_da_janela():
                        self.executar(vencidas)
                    else:
                        self.log("Fora do horário permitido, execução ignorada.")

        # coluna "próxima execução"
        for c in self.cfg["campanhas"]:
            if self.tree.exists(c["id"]):
                p = self.proxima.get(c["id"]) if self.rodando else None
                self.tree.set(c["id"], "proxima", p.strftime("%H:%M:%S") if p else "-")

        self.contador += 1
        if self.contador % 30 == 0:
            self.refresh_tree()

        # status
        if self.tocando:
            if self.esperando:
                self.lbl_status.config(text="ESPERANDO MÚSICA", bg="#ca8a04")
                self.lbl_info.config(
                    text=f"{self.tocando_nomes} entra assim que a música atual do Spotify terminar")
            else:
                self.lbl_status.config(text="TOCANDO", bg="#ea580c")
                self.lbl_info.config(text=f"Campanha em execução: {self.tocando_nomes}")
            self.btn_interromper.config(state="normal")
        else:
            self.btn_interromper.config(state="disabled")
            if self.rodando:
                self.lbl_status.config(text="AGUARDANDO", bg="#16a34a")
                if self.proxima:
                    cid = min(self.proxima, key=self.proxima.get)
                    nome = next((c["nome"] for c in self.cfg["campanhas"] if c["id"] == cid), "")
                    self.lbl_info.config(
                        text=f'Próxima: "{nome}" às {self.proxima[cid]:%H:%M:%S} (em {fmt_td(self.proxima[cid] - agora)})')
                else:
                    self.lbl_info.config(text="Nenhuma campanha ativa.")
            else:
                self.lbl_status.config(text="PARADO", bg="#6b7280")
                self.lbl_info.config(text="Agendador parado. Clique em Iniciar para começar.")
        self.after(1000, self.tick)

    # ------------------------------------------------------ reprodução ---
    def tocar_agora(self):
        if self.tocando:
            messagebox.showinfo("Aguarde", "Já existe uma campanha tocando.")
            return
        sel = self.selecionadas()
        if not sel:
            messagebox.showinfo("Selecione", "Selecione uma ou mais campanhas na lista.")
            return
        self.executar(sel, manual=True)

    def interromper(self):
        self.stop_evt.set()
        self.log("Interrompendo áudio...")

    def selecionar_arquivos(self, c):
        arqs = listar_arquivos(c["pasta"])
        if not arqs:
            return []
        if c["modo"] == "todas":
            return arqs
        if c["modo"] == "rodizio":
            i = c.get("rodizio_idx", 0) % len(arqs)
            c["rodizio_idx"] = (i + 1) % len(arqs)
            return [arqs[i]]
        return [random.choice(arqs)]

    def executar(self, camps, manual=False):
        self.tocando = True
        self.tocando_nomes = ", ".join(c["nome"] for c in camps)
        self.stop_evt.clear()
        self.thread = threading.Thread(target=self._worker, args=(camps, manual), daemon=True)
        self.thread.start()

    def esperar_fim_da_musica(self):
        """Espera o título da faixa mudar (música terminou). Tem tempo limite."""
        atual = spotify_faixa()
        if atual is None:
            return  # pausado ou não encontrado: não há o que esperar
        limite = time.time() + self.cfg["espera_max_min"] * 60
        self.esperando = True
        self.log(f"Aguardando o fim de: {atual}")
        try:
            while not self.stop_evt.is_set():
                time.sleep(0.3)
                if spotify_faixa() != atual:
                    self.log("Música terminou.")
                    return
                if time.time() > limite:
                    self.log("Tempo máximo de espera atingido, seguindo mesmo assim.")
                    return
        finally:
            self.esperando = False

    def _worker(self, camps, manual):
        pausou = False
        try:
            if pygame is None:
                self.log("pygame não instalado. Rode: pip install pygame-ce")
                return
            fila = []
            for c in camps:
                arqs = self.selecionar_arquivos(c)
                if not arqs:
                    self.log(f'"{c["nome"]}": nenhum áudio encontrado na pasta.')
                fila += [(c["nome"], a) for a in arqs]
            self.salvar()
            if not fila:
                return

            if self.cfg.get("esperar_musica") and not manual:
                self.esperar_fim_da_musica()
                if self.stop_evt.is_set():
                    return

            self.log(f"Iniciando: {self.tocando_nomes} ({len(fila)} áudio(s))")
            if self.cfg["verificar_spotify"]:
                estado = spotify_tocando()
                if estado is False:
                    self.log("Spotify já estava pausado, não será retomado.")
                else:
                    if estado is None:
                        self.log("Spotify não localizado, enviando Play/Pause mesmo assim.")
                    tecla_play_pause()
                    pausou = True
                    self.log("Spotify pausado.")
            else:
                tecla_play_pause()
                pausou = True
                self.log("Spotify pausado.")
            time.sleep(1.5)

            pygame.mixer.init()
            for nome, arq in fila:
                if self.stop_evt.is_set():
                    break
                self.log(f'[{nome}] tocando: {os.path.basename(arq)}')
                try:
                    pygame.mixer.music.load(arq)
                    pygame.mixer.music.set_volume(self.cfg["volume"] / 100)
                    pygame.mixer.music.play()
                    while pygame.mixer.music.get_busy() and not self.stop_evt.is_set():
                        pygame.mixer.music.set_volume(self.cfg["volume"] / 100)
                        time.sleep(0.2)
                    pygame.mixer.music.stop()
                except Exception as e:
                    self.log(f"Erro ao tocar {os.path.basename(arq)}: {e}")
            try:
                pygame.mixer.music.unload()
                pygame.mixer.quit()
            except Exception:
                pass
        except Exception as e:
            self.log(f"Erro: {e}")
        finally:
            if pausou:
                time.sleep(1)
                tecla_play_pause()
                self.log("Spotify retomado.")
            self.log("Campanha finalizada.")
            self.tocando = False

    def fechar(self):
        if self.tocando:
            if not messagebox.askyesno("Sair", "Há uma campanha tocando. Interromper e sair?"):
                return
            self.stop_evt.set()
            if self.thread:
                self.thread.join(timeout=6)
        self.salvar()
        self.destroy()


# Logo do CIIR (PNG com fundo transparente, embutida para o app ser um arquivo só)
LOGO_CIIR_B64 = """
iVBORw0KGgoAAAANSUhEUgAAALQAAABICAMAAABoQy9iAAAKMGlDQ1BJQ0MgUHJvZmlsZQAAeJydlndUVNcWh8+9d3qhzTAUKUPv
vQ0gvTep0kRhmBlgKAMOMzSxIaICEUVEBBVBgiIGjIYisSKKhYBgwR6QIKDEYBRRUXkzslZ05eW9l5ffH2d9a5+99z1n733WugCQ
vP25vHRYCoA0noAf4uVKj4yKpmP7AQzwAAPMAGCyMjMCQj3DgEg+Hm70TJET+CIIgDd3xCsAN428g+h08P9JmpXBF4jSBInYgs3J
ZIm4UMSp2YIMsX1GxNT4FDHDKDHzRQcUsbyYExfZ8LPPIjuLmZ3GY4tYfOYMdhpbzD0i3pol5IgY8RdxURaXky3iWyLWTBWmcUX8
VhybxmFmAoAiie0CDitJxKYiJvHDQtxEvBQAHCnxK47/igWcHIH4Um7pGbl8bmKSgK7L0qOb2doy6N6c7FSOQGAUxGSlMPlsult6
WgaTlwvA4p0/S0ZcW7qoyNZmttbWRubGZl8V6r9u/k2Je7tIr4I/9wyi9X2x/ZVfej0AjFlRbXZ8scXvBaBjMwDy97/YNA8CICnq
W/vAV/ehieclSSDIsDMxyc7ONuZyWMbigv6h/+nwN/TV94zF6f4oD92dk8AUpgro4rqx0lPThXx6ZgaTxaEb/XmI/3HgX5/DMIST
wOFzeKKIcNGUcXmJonbz2FwBN51H5/L+UxP/YdiftDjXIlEaPgFqrDGQGqAC5Nc+gKIQARJzQLQD/dE3f3w4EL+8CNWJxbn/LOjf
s8Jl4iWTm/g5zi0kjM4S8rMW98TPEqABAUgCKlAAKkAD6AIjYA5sgD1wBh7AFwSCMBAFVgEWSAJpgA+yQT7YCIpACdgBdoNqUAsa
QBNoASdABzgNLoDL4Dq4AW6DB2AEjIPnYAa8AfMQBGEhMkSBFCBVSAsygMwhBuQIeUD+UAgUBcVBiRAPEkL50CaoBCqHqqE6qAn6
HjoFXYCuQoPQPWgUmoJ+h97DCEyCqbAyrA2bwAzYBfaDw+CVcCK8Gs6DC+HtcBVcDx+D2+EL8HX4NjwCP4dnEYAQERqihhghDMQN
CUSikQSEj6xDipFKpB5pQbqQXuQmMoJMI+9QGBQFRUcZoexR3qjlKBZqNWodqhRVjTqCakf1oG6iRlEzqE9oMloJbYC2Q/ugI9GJ
6Gx0EboS3YhuQ19C30aPo99gMBgaRgdjg/HGRGGSMWswpZj9mFbMecwgZgwzi8ViFbAGWAdsIJaJFWCLsHuxx7DnsEPYcexbHBGn
ijPHeeKicTxcAa4SdxR3FjeEm8DN46XwWng7fCCejc/Fl+Eb8F34Afw4fp4gTdAhOBDCCMmEjYQqQgvhEuEh4RWRSFQn2hKDiVzi
BmIV8TjxCnGU+I4kQ9InuZFiSELSdtJh0nnSPdIrMpmsTXYmR5MF5O3kJvJF8mPyWwmKhLGEjwRbYr1EjUS7xJDEC0m8pJaki+Qq
yTzJSsmTkgOS01J4KW0pNymm1DqpGqlTUsNSs9IUaTPpQOk06VLpo9JXpSdlsDLaMh4ybJlCmUMyF2XGKAhFg+JGYVE2URoolyjj
VAxVh+pDTaaWUL+j9lNnZGVkLWXDZXNka2TPyI7QEJo2zYeWSiujnaDdob2XU5ZzkePIbZNrkRuSm5NfIu8sz5Evlm+Vvy3/XoGu
4KGQorBToUPhkSJKUV8xWDFb8YDiJcXpJdQl9ktYS4qXnFhyXwlW0lcKUVqjdEipT2lWWUXZSzlDea/yReVpFZqKs0qySoXKWZUp
VYqqoypXtUL1nOozuizdhZ5Kr6L30GfUlNS81YRqdWr9avPqOurL1QvUW9UfaRA0GBoJGhUa3RozmqqaAZr5ms2a97XwWgytJK09
Wr1ac9o62hHaW7Q7tCd15HV8dPJ0mnUe6pJ1nXRX69br3tLD6DH0UvT2693Qh/Wt9JP0a/QHDGADawOuwX6DQUO0oa0hz7DecNiI
ZORilGXUbDRqTDP2Ny4w7jB+YaJpEm2y06TX5JOplWmqaYPpAzMZM1+zArMus9/N9c1Z5jXmtyzIFp4W6y06LV5aGlhyLA9Y3rWi
WAVYbbHqtvpobWPNt26xnrLRtImz2WczzKAyghiljCu2aFtX2/W2p23f2VnbCexO2P1mb2SfYn/UfnKpzlLO0oalYw7qDkyHOocR
R7pjnONBxxEnNSemU73TE2cNZ7Zzo/OEi55Lsssxlxeupq581zbXOTc7t7Vu590Rdy/3Yvd+DxmP5R7VHo891T0TPZs9Z7ysvNZ4
nfdGe/t57/Qe9lH2Yfk0+cz42viu9e3xI/mF+lX7PfHX9+f7dwXAAb4BuwIeLtNaxlvWEQgCfQJ3BT4K0glaHfRjMCY4KLgm+GmI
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
dsiUDAulAAAAAElFTkSuQmCC
"""


if __name__ == "__main__":
    App().mainloop()