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

APP_DIR = os.path.dirname(os.path.abspath(sys.argv[0]))
CONFIG_FILE = os.path.join(APP_DIR, "config_campanhas.json")
LOG_FILE = os.path.join(APP_DIR, "campanhas.log")
EXTENSOES = (".mp3", ".wav", ".ogg")

MODOS = {
    "todas": "Todas em sequência",
    "rodizio": "Uma por vez (rodízio)",
    "aleatoria": "Uma aleatória",
}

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
        topo = tk.Frame(self, bg="#111827", padx=20, pady=14)
        topo.pack(fill="x")
        tk.Label(topo, text="Painel de Campanhas", bg="#111827", fg="white",
                 font=("Segoe UI", 16, "bold")).grid(row=0, column=0, sticky="w")
        self.lbl_status = tk.Label(topo, text="PARADO", bg="#6b7280", fg="white",
                                   font=("Segoe UI", 11, "bold"), padx=12, pady=3)
        self.lbl_status.grid(row=0, column=1, padx=16)
        self.lbl_info = tk.Label(topo, text="", bg="#111827", fg="#d1d5db", font=("Segoe UI", 10))
        self.lbl_info.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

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
        for c, t, w, a in [("ativa", "Ativa", 55, "center"), ("nome", "Nome", 160, "w"),
                           ("pasta", "Pasta", 200, "w"), ("intervalo", "A cada", 75, "center"),
                           ("modo", "Modo", 160, "w"), ("arquivos", "Áudios", 60, "center"),
                           ("proxima", "Próxima execução", 120, "center")]:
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


if __name__ == "__main__":
    App().mainloop()