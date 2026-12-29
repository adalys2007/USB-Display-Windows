"""USB-Display native Windows desktop dashboard (Tk/ttk)."""
from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from desktop_controller import DesktopOptions, DesktopSession, load_options, save_options
from runtime_support import app_dir

BG="#101722"; PANEL="#172332"; FIELD="#101b29"; BORDER="#2b3a4d"
FG="#e8eef5"; MUTED="#9aadc0"; ACCENT="#2dd4bf"; BLUE="#3676ff"
GOOD="#4ade80"; WARN="#fbbf24"; BAD="#fb7185"
AUTO_DEVICE="Automatique (USB unique)"
ENCODERS={"Automatique":"auto","NVIDIA NVENC":"nvenc","Intel Quick Sync":"qsv",
          "AMD AMF":"amf","CPU · x264":"x264"}
RENDERERS={"Automatique · natif":"auto","Vidéo native":"native","Canvas 2D":"canvas","WebGL":"gl","RAF (test)":"raf"}
DECODERS={"Matériel préféré":"hw","Automatique":"auto","Logiciel préféré":"sw"}


def display_choice(mapping,value):
    return next((k for k,v in mapping.items() if v==value),next(iter(mapping)))


class DesktopApp:
    def __init__(self,root,discover=True):
        self.root=root
        self.options=load_options()
        self.session=None
        self.discovery=queue.SimpleQueue()
        self.discovering=False
        self.closing=False
        self.devices={AUTO_DEVICE:""}
        self.setting_widgets=[]
        self.url=""
        root.title("USB-Display")
        root.configure(bg=BG)
        root.minsize(880,650)
        w=min(1060,root.winfo_screenwidth()-40)
        h=min(750,root.winfo_screenheight()-80)
        root.geometry(f"{max(880,w)}x{max(650,h)}")
        icon=Path(__file__).with_name("usb-display.ico")
        if icon.is_file() and sys.platform=="win32":
            try: root.iconbitmap(str(icon))
            except tk.TclError: pass
        self.style()
        self.vars={
            "device":tk.StringVar(value=AUTO_DEVICE),
            "resolution":tk.StringVar(value=self.options.resolution),
            "fps":tk.StringVar(value=str(self.options.fps)),
            "bitrate":tk.StringVar(value=str(self.options.bitrate)),
            "encoder":tk.StringVar(value=display_choice(ENCODERS,self.options.encoder)),
            "renderer":tk.StringVar(value=display_choice(RENDERERS,self.options.phone_renderer)),
            "decoder":tk.StringVar(value=display_choice(DECODERS,self.options.phone_decoder)),
            "port":tk.StringVar(value=str(self.options.port)),
            "audio":tk.BooleanVar(value=self.options.audio),
            "touch":tk.BooleanVar(value=self.options.touch),
            "adb":tk.StringVar(value=self.options.adb),
        }
        self.build()
        self.root.protocol("WM_DELETE_WINDOW",self.on_close)
        if discover:
            self.refresh()
            self.root.after(100,self.poll)

    def style(self):
        s=ttk.Style(self.root); s.theme_use("clam")
        self.root.option_add("*Font","{Segoe UI} 10")
        self.root.option_add("*TCombobox*Listbox.background",FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground",FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground",BLUE)
        s.configure("TFrame",background=BG)
        s.configure("Card.TFrame",background=PANEL)
        s.configure("TLabel",background=BG,foreground=FG,font=("Segoe UI",10))
        s.configure("Card.TLabel",background=PANEL,foreground=FG)
        s.configure("Muted.TLabel",background=PANEL,foreground=MUTED,font=("Segoe UI",9))
        s.configure("Heading.TLabel",background=PANEL,foreground=FG,font=("Segoe UI",13,"bold"))
        s.configure("Title.TLabel",background=BG,foreground=FG,font=("Segoe UI",22,"bold"))
        s.configure("Accent.TLabel",background=BG,foreground=ACCENT,font=("Segoe UI",10,"bold"))
        s.configure("TButton",background=FIELD,foreground=FG,bordercolor=BORDER,
                    padding=(10,7),font=("Segoe UI",10),relief="flat")
        s.map("TButton",background=[("active",BORDER),("disabled",PANEL)],foreground=[("disabled","#607184")])
        s.configure("Primary.TButton",background=BLUE,foreground="white",bordercolor=BLUE,
                    font=("Segoe UI",11,"bold"),padding=(12,10))
        s.map("Primary.TButton",background=[("active","#4a87ff"),("disabled",FIELD)],foreground=[("disabled","#607184")])
        s.configure("Stop.TButton",background="#352935",foreground="#fda4af",bordercolor="#694053",
                    font=("Segoe UI",11,"bold"),padding=(12,10))
        s.map("Stop.TButton",background=[("active","#59323f"),("disabled",FIELD)],foreground=[("disabled","#607184")])
        for name in ("TEntry","TCombobox","TSpinbox"):
            s.configure(name,fieldbackground=FIELD,background=FIELD,foreground=FG,
                        bordercolor=BORDER,lightcolor=BORDER,darkcolor=BORDER,arrowcolor=FG,
                        padding=5,insertcolor=FG)
            s.map(name,fieldbackground=[("readonly",FIELD),("disabled",PANEL)],
                  foreground=[("readonly",FG),("disabled","#607184")],
                  selectbackground=[("readonly",FIELD)],selectforeground=[("readonly",FG)])
        s.configure("TCheckbutton",background=PANEL,foreground=FG,focuscolor=PANEL,
                    indicatorcolor=FIELD,padding=(0,4))
        s.map("TCheckbutton",background=[("active",PANEL)],foreground=[("disabled","#607184")])
        s.configure("Vertical.TScrollbar",background=BORDER,troughcolor=FIELD,arrowcolor=MUTED)

    def section(self,parent,text,row):
        ttk.Label(parent,text=text,style="Heading.TLabel").grid(row=row,column=0,columnspan=2,sticky="w",pady=(1,7))

    def field(self,parent,row,label,key,values=None,width=17):
        ttk.Label(parent,text=label,style="Muted.TLabel").grid(row=row,column=0,sticky="w",pady=3,padx=(0,8))
        if values is None:
            w=ttk.Entry(parent,textvariable=self.vars[key],width=width)
            self.setting_widgets.append((w,"normal"))
        else:
            w=ttk.Combobox(parent,textvariable=self.vars[key],values=values,state="readonly",width=width)
            self.setting_widgets.append((w,"readonly"))
        w.grid(row=row,column=1,sticky="ew",pady=3)
        return w

    def build(self):
        root=self.root
        root.columnconfigure(0,weight=1); root.rowconfigure(1,weight=1)
        header=ttk.Frame(root,padding=(22,15,22,9));header.grid(row=0,column=0,sticky="ew")
        header.columnconfigure(0,weight=1)
        ttk.Label(header,text="USB-Display",style="Title.TLabel").grid(row=0,column=0,sticky="w")
        ttk.Label(header,text="Écran étendu Windows 11 · USB / Internet",foreground=MUTED).grid(row=1,column=0,sticky="w")
        self.status=tk.Label(header,text="PRÊT",bg="#1c3331",fg=ACCENT,padx=14,pady=7,
                             font=("Segoe UI",10,"bold"))
        self.status.grid(row=0,column=1,rowspan=2,sticky="e")

        body=ttk.Frame(root,padding=(22,5,22,18));body.grid(row=1,column=0,sticky="nsew")
        body.columnconfigure(0,minsize=310);body.columnconfigure(1,weight=1)
        body.rowconfigure(0,weight=1)
        left=ttk.Frame(body,style="Card.TFrame",padding=16)
        left.grid(row=0,column=0,sticky="nsew",padx=(0,12))
        left.columnconfigure(1,weight=1)
        self.section(left,"Configuration",0)
        self.device_box=self.field(left,1,"Téléphone","device",(AUTO_DEVICE,),19)
        self.refresh_btn=ttk.Button(left,text="Actualiser USB",command=self.refresh)
        self.refresh_btn.grid(row=2,column=0,columnspan=2,sticky="ew",pady=(1,7))
        self.device_note=ttk.Label(left,text="Recherche USB…",style="Muted.TLabel",wraplength=280)
        self.device_note.grid(row=3,column=0,columnspan=2,sticky="w",pady=(0,9))
        # Editable resolution supports the original custom mode.
        self.res_box=self.field(left,4,"Résolution","resolution",("auto","854x480","960x540","1280x720","1600x900","1920x1080"),19)
        self.res_box.configure(state="normal");self.setting_widgets[-1]=(self.res_box,"normal")
        fps_box=self.field(left,5,"FPS","fps",("30","60","90","120"),19)
        fps_box.configure(state="normal");self.setting_widgets[-1]=(fps_box,"normal")
        self.field(left,6,"Bitrate (kbps)","bitrate",None)
        self.field(left,7,"Encodeur","encoder",tuple(ENCODERS))
        self.field(left,8,"Rendu Android","renderer",tuple(RENDERERS))
        self.field(left,9,"Décodage","decoder",tuple(DECODERS))
        self.field(left,10,"Port USB","port",None)
        audio=ttk.Checkbutton(left,text="Audio du PC",variable=self.vars["audio"])
        touch=ttk.Checkbutton(left,text="Écran tactile",variable=self.vars["touch"])
        audio.grid(row=11,column=0,columnspan=2,sticky="w",pady=(6,0))
        touch.grid(row=12,column=0,columnspan=2,sticky="w")
        self.setting_widgets.extend(((audio,"normal"),(touch,"normal")))
        adbrow=ttk.Frame(left,style="Card.TFrame");adbrow.grid(row=13,column=0,columnspan=2,sticky="ew",pady=(6,0))
        adbrow.columnconfigure(0,weight=1)
        self.adb_note=ttk.Label(adbrow,text="ADB : automatique" if not self.vars["adb"].get() else "ADB : personnalisé",style="Muted.TLabel")
        self.adb_note.grid(row=0,column=0,sticky="w")
        browse=ttk.Button(adbrow,text="ADB…",command=self.choose_adb);browse.grid(row=0,column=1,sticky="e")
        self.setting_widgets.append((browse,"normal"))
        internet=ttk.Button(adbrow,text="Internet…",command=self.start_internet)
        internet.grid(row=1,column=0,columnspan=2,sticky="ew",pady=(5,0))
        self.setting_widgets.append((internet,"normal"))
        left.rowconfigure(14,weight=1)
        controls=ttk.Frame(left,style="Card.TFrame");controls.grid(row=15,column=0,columnspan=2,sticky="ew",pady=(14,0))
        controls.columnconfigure((0,1),weight=1)
        self.start_btn=ttk.Button(controls,text="Démarrer",style="Primary.TButton",command=self.start)
        self.start_btn.grid(row=0,column=0,sticky="ew",padx=(0,4))
        self.stop_btn=ttk.Button(controls,text="Arrêter",style="Stop.TButton",command=self.stop,state="disabled")
        self.stop_btn.grid(row=0,column=1,sticky="ew",padx=(4,0))

        right=ttk.Frame(body);right.grid(row=0,column=1,sticky="nsew")
        right.columnconfigure(0,weight=1);right.rowconfigure(2,weight=1)
        overview=ttk.Frame(right,style="Card.TFrame",padding=16)
        overview.grid(row=0,column=0,sticky="ew",pady=(0,12));overview.columnconfigure(1,weight=1)
        ttk.Label(overview,text="Session",style="Heading.TLabel").grid(row=0,column=0,sticky="w")
        self.viewer=tk.Label(overview,text="Hors ligne",bg=PANEL,fg=MUTED,font=("Segoe UI",10,"bold"))
        self.viewer.grid(row=0,column=1,sticky="e")
        self.session_info=ttk.Label(overview,text="Connecte ton téléphone en USB.",style="Card.TLabel",wraplength=550)
        self.session_info.grid(row=1,column=0,columnspan=2,sticky="w",pady=(9,3))
        self.detail=ttk.Label(overview,text="Écran virtuel inactif",style="Muted.TLabel",wraplength=520)
        self.detail.grid(row=2,column=0,columnspan=2,sticky="w")
        self.url_label=ttk.Label(overview,text="http://localhost:8443",style="Muted.TLabel")
        self.url_label.grid(row=3,column=0,sticky="w",pady=(8,0))
        self.copy_url=ttk.Button(overview,text="Copier URL",command=self.copy_address,state="disabled")
        self.copy_url.grid(row=3,column=1,sticky="e",pady=(6,0))

        metrics=ttk.Frame(right);metrics.grid(row=1,column=0,sticky="ew",pady=(0,12))
        self.metric_values={}
        for i,(key,label) in enumerate((("drawn","FPS Android"),("encoded","FPS encodés"),("mbps","Débit"))):
            metrics.columnconfigure(i,weight=1,uniform="metrics")
            card=ttk.Frame(metrics,style="Card.TFrame",padding=(14,12));card.grid(row=0,column=i,sticky="nsew",padx=(0,8) if i<2 else 0)
            ttk.Label(card,text=label,style="Muted.TLabel").pack(anchor="w")
            value=tk.Label(card,text="—",fg=ACCENT,bg=PANEL,font=("Segoe UI",23,"bold"))
            value.pack(anchor="w",pady=(4,0));self.metric_values[key]=value

        logcard=ttk.Frame(right,style="Card.TFrame",padding=14);logcard.grid(row=2,column=0,sticky="nsew")
        logcard.rowconfigure(2,weight=1);logcard.columnconfigure(0,weight=1)
        ttk.Label(logcard,text="Activité",style="Heading.TLabel").grid(row=0,column=0,sticky="w")
        clear=ttk.Button(logcard,text="Copier le journal",command=self.copy_log);clear.grid(row=0,column=1,sticky="e")
        self.telemetry=ttk.Label(logcard,text="Capture —  ·  Envoi —  ·  Latence encodeur —",style="Muted.TLabel",wraplength=550)
        self.telemetry.grid(row=1,column=0,columnspan=2,sticky="w",pady=(6,7))
        textframe=ttk.Frame(logcard,style="Card.TFrame");textframe.grid(row=2,column=0,columnspan=2,sticky="nsew")
        textframe.columnconfigure(0,weight=1);textframe.rowconfigure(0,weight=1)
        self.log_widget=tk.Text(textframe,height=7,bg=FIELD,fg=MUTED,insertbackground=FG,
                                relief="flat",wrap="word",font=("Consolas",10),padx=10,pady=8,
                                state="disabled",selectbackground=BLUE)
        self.log_widget.grid(row=0,column=0,sticky="nsew")
        scrollbar=ttk.Scrollbar(textframe,orient="vertical",command=self.log_widget.yview)
        scrollbar.grid(row=0,column=1,sticky="ns");self.log_widget.configure(yscrollcommand=scrollbar.set)
        actions=ttk.Frame(logcard,style="Card.TFrame");actions.grid(row=3,column=0,columnspan=2,sticky="ew",pady=(10,0))
        actions.columnconfigure((0,1,2),weight=1)
        self.open_btn=ttk.Button(actions,text="Rouvrir écran",command=lambda:self.action("open"),state="disabled")
        self.key_btn=ttk.Button(actions,text="Image clé",command=lambda:self.action("keyframe"),state="disabled")
        self.audio_btn=ttk.Button(actions,text="Audio ON/OFF",command=lambda:self.action("audio"),state="disabled")
        for i,b in enumerate((self.open_btn,self.key_btn,self.audio_btn)):
            b.grid(row=0,column=i,sticky="ew",padx=(0,6) if i<2 else 0)
        self.append_log("Prêt. Branche le téléphone et autorise le débogage USB.")

    def append_log(self,message):
        t=datetime.now().strftime("%H:%M:%S")
        at_end=self.log_widget.yview()[1]>=.98
        self.log_widget.configure(state="normal")
        self.log_widget.insert("end",f"[{t}] {message}\n")
        try:
            lines=int(self.log_widget.index("end-1c").split(".")[0])
            if lines>300:self.log_widget.delete("1.0",f"{lines-300}.0")
        except ValueError: pass
        if at_end:self.log_widget.see("end")
        self.log_widget.configure(state="disabled")

    def choose_adb(self):
        path=filedialog.askopenfilename(title="Sélectionner adb.exe",filetypes=[("ADB","adb.exe"),("Exécutables","*.exe")])
        if path:
            self.vars["adb"].set(path);self.adb_note.configure(text="ADB : personnalisé");self.refresh()

    def refresh(self):
        if self.discovering or self.session:return
        self.discovering=True
        self.refresh_btn.configure(state="disabled")
        self.start_btn.configure(state="disabled")
        self.device_note.configure(text="Recherche USB…")
        exe=self.vars["adb"].get() or None
        def work():
            try:
                from adb_manager import ADB
                adb=ADB(exe); all_devices,usb=adb.discover()
                self.discovery.put((usb,all_devices,None))
            except Exception as exc:self.discovery.put(([],[],str(exc)))
        threading.Thread(target=work,name="adb-discovery",daemon=True).start()

    def receive_discovery(self):
        try:usb,all_devices,error=self.discovery.get_nowait()
        except queue.Empty:return
        self.discovering=False
        self.devices={AUTO_DEVICE:""}
        for d in usb:
            status="autorisé" if d.state=="device" else d.state
            self.devices[f"{d.serial} · {status}"]=d.serial
        self.device_box.configure(values=tuple(self.devices))
        self.vars["device"].set(AUTO_DEVICE)
        ready=[d for d in usb if d.state=="device"]
        # Auto mode calls the original ADB selector which refuses ambiguity.
        if len(ready)>1:
            note=f"{len(ready)} appareils autorisés : sélectionne le téléphone."
        elif len(ready)==1:
            note="Téléphone USB autorisé."
        elif error:
            note="ADB indisponible : vérifie l'installation."
            self.append_log(error)
        else:
            note="Aucun USB autorisé. Déverrouille et accepte le débogage."
            if all_devices:self.append_log("ADB : "+", ".join(f"{d.serial}: {d.state}" for d in all_devices))
        self.device_note.configure(text=note)
        if not self.session:
            self.refresh_btn.configure(state="normal")
            self.start_btn.configure(state="normal")

    def read_options(self):
        v=self.vars
        return DesktopOptions(resolution=v["resolution"].get().strip().lower(),fps=int(v["fps"].get()),
            bitrate=int(v["bitrate"].get()),encoder=ENCODERS[v["encoder"].get()],
            serial=self.devices.get(v["device"].get(),""),audio=v["audio"].get(),touch=v["touch"].get(),
            phone_renderer=RENDERERS[v["renderer"].get()],phone_decoder=DECODERS[v["decoder"].get()],
            port=int(v["port"].get()),adb=v["adb"].get())

    def lock_settings(self,locked):
        for widget,normal in self.setting_widgets:widget.configure(state="disabled" if locked else normal)
        self.refresh_btn.configure(state="disabled" if locked or self.discovering else "normal")
        self.start_btn.configure(state="disabled" if locked or self.discovering else "normal")
        self.stop_btn.configure(state="normal" if locked else "disabled")

    def start_internet(self):
        if self.session or self.discovering:return
        relay=simpledialog.askstring("Internet — relais privé","Adresse HTTPS du relais de confiance :",parent=self.root)
        if not relay:return
        secret=simpledialog.askstring("Internet — authentification","Clé secrète du relais :",show="*",parent=self.root)
        if not secret:return
        if not messagebox.askyesno("Autoriser une session Internet",
            "Le relais de confiance transmettra l'écran virtuel et, si activés, l'audio et le tactile. "
            "Seule la personne possédant le lien privé pourra se connecter. "
            "Démarrer cette session ?",parent=self.root):return
        self.start(relay.strip(),secret.strip())

    def start(self,relay="",secret=""):
        if self.session or self.discovering:return
        try:
            options=self.read_options()
            if relay:
                options=replace(options,internet_relay=relay,relay_secret=secret,serial="",adb="")
            session=DesktopSession(options)
        except Exception as exc:
            messagebox.showerror("Configuration invalide",str(exc),parent=self.root);return
        try:save_options(options)
        except OSError as exc:self.append_log(f"Réglages non enregistrés : {exc}")
        self.options=replace(options,relay_secret="")
        self.session=session
        self.url="" if relay else f"http://localhost:{options.port}"
        if not relay and (options.phone_renderer,options.phone_decoder)!=("auto","hw"):
            self.url+=f"/?profile={options.phone_renderer}-{options.phone_decoder}"
        self.url_label.configure(text=self.url)
        self.lock_settings(True)
        self.status.configure(text="DÉMARRAGE",fg=WARN,bg="#3b3020")
        self.append_log("Démarrage de l'écran virtuel…")
        try:session.start()
        except Exception as exc:
            self.session=None;self.lock_settings(False);self.append_log(str(exc))

    def stop(self):
        if self.session:
            self.session.stop()
            self.stop_btn.configure(state="disabled")
            self.status.configure(text="ARRÊT…",fg=WARN,bg="#3b3020")
            self.append_log("Arrêt demandé. Nettoyage du tactile, du tunnel et de l'écran…")

    def action(self,name):
        if self.session and self.session.bridge.action(name):
            if name=="keyframe":self.append_log("Image clé demandée.")

    def update_session(self,phase,state):
        if phase=="starting":
            self.status.configure(text="DÉMARRAGE",fg=WARN,bg="#3b3020")
        elif phase=="stopping":
            self.status.configure(text="ARRÊT…",fg=WARN,bg="#3b3020")
            self.stop_btn.configure(state="disabled")
        elif phase=="running":
            self.status.configure(text="CONNECTÉ" if state and state.client_connected else "EN ATTENTE",fg=GOOD if state and state.client_connected else WARN,bg="#1c3331" if state and state.client_connected else "#3b3020")
        ready=phase=="running"
        for button in (self.open_btn,self.key_btn,self.audio_btn):
            button.configure(state="normal" if ready else "disabled")
        self.copy_url.configure(state="normal" if ready and state and state.pairing_url else "disabled")
        if not state:return
        if state.transport_mode=="Internet":
            self.open_btn.configure(text="Autoriser le téléphone",
                state="normal" if ready and state.remote_pending else "disabled",
                command=lambda:self.action("approve"))
        else:
            self.open_btn.configure(text="Rouvrir écran",command=lambda:self.action("open"))
        if state.pairing_url:
            self.url=state.pairing_url
            self.url_label.configure(text="Lien de session privé · Copier")
        self.viewer.configure(text="Autorisation requise" if state.remote_pending else "En direct" if state.client_connected else "En attente" if (state.adb_tunnel or state.relay_connected) else "Hors ligne",
                              fg=GOOD if state.client_connected else MUTED)
        self.session_info.configure(text=f"{state.transport_mode} · {state.device_name}  ·  {state.resolution} @ {state.fps_target} FPS")
        self.detail.configure(text=f"{state.monitor_name if state.monitor_active else 'Écran inactif'}   ·   {state.encoder_label}   ·   Tactile {'ON' if state.touch_enabled else 'OFF'}   ·   Audio {'ON' if state.audio_enabled else 'OFF'}")
        self.audio_btn.configure(text="Couper audio" if state.audio_enabled else "Activer audio")
        self.metric_values["drawn"].configure(text=f"{state.browser_stats[2]:.1f}" if state.browser_stats else "—")
        self.metric_values["encoded"].configure(text=f"{state.encode_fps:.1f}" if state.monitor_active else "—")
        self.metric_values["mbps"].configure(text=f"{state.throughput_mbps:.2f}" if state.client_connected else "—")
        renderer=state.browser_stats[6] if state.browser_stats and len(state.browser_stats)>6 else "—"
        self.telemetry.configure(text=f"Capture {state.capture_fps:.0f} FPS  ·  Envoi {state.live_fps:.1f} FPS  ·  Encodage {state.encode_ms:.1f} ms  ·  Rendu {renderer}")

    def poll(self):
        self.receive_discovery()
        if self.session:
            bridge=self.session.bridge
            while True:
                try:self.append_log(bridge.logs.get_nowait())
                except queue.Empty:break
            phase,state,result=bridge.snapshot()
            self.update_session(phase,state)
            if result is not None and not self.session.running():
                failed=result!=0
                self.session=None
                self.url=""
                self.url_label.configure(text="—")
                self.lock_settings(False)
                self.status.configure(text="ERREUR" if failed else "PRÊT",fg=BAD if failed else ACCENT,bg="#412631" if failed else "#1c3331")
                self.viewer.configure(text="Hors ligne",fg=MUTED)
                self.detail.configure(text="Consulte le journal de nettoyage." if failed else "Écran virtuel inactif")
                for m in self.metric_values.values():m.configure(text="—")
                self.telemetry.configure(text="Capture —  ·  Envoi —  ·  Latence encodeur —")
                if self.closing:
                    if failed:
                        self.closing=False
                        messagebox.showwarning("Nettoyage incomplet",
                            "La session a signalé une erreur. Consulte et copie le journal avant de fermer.",parent=self.root)
                    else:
                        self.root.destroy();return
        self.root.after(100,self.poll)

    def copy_address(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.url)

    def copy_log(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.log_widget.get("1.0","end-1c"))

    def on_close(self):
        if self.session:
            if self.closing:return
            if not messagebox.askyesno("Arrêter USB-Display","Arrêter la session et fermer la fenêtre ?",parent=self.root):return
            self.closing=True;self.stop()
        else:self.root.destroy()


def platform_ok():
    return sys.platform=="win32" and struct.calcsize("P")==8 and sys.getwindowsversion().build>=22000


def self_test():
    """Build smoke test: import frozen native modules; never create a display."""
    report={"ok":False}
    try:
        if not platform_ok():raise RuntimeError("Windows 11 x64 required")
        import av, numpy, cv2, soundcard, win32api
        from windows_capture import load_wgc
        from encoder import H264Encoder
        from adb_manager import ADB
        from windows_display import dpi_awareness
        load_wgc()
        html=Path(__file__).with_name("index.html")
        if not html.is_file():raise RuntimeError("index.html missing in bundle")
        enc=H264Encoder(320,240,30,500,"x264",lambda _:None)
        try:
            assert enc.encode(numpy.zeros((240,320,4),dtype=numpy.uint8),True),"No H.264 packet"
        finally:enc.close()
        adb=ADB();adb.run("version",selected=False)
        dpi_awareness()
        test_root=tk.Tk();test_root.withdraw()
        try:
            DesktopApp(test_root,discover=False)
            test_root.update_idletasks()
        finally:test_root.destroy()
        report.update(ok=True,python=sys.version,pyav=av.__version__,adb=adb.exe)
    except Exception as exc:
        import traceback
        report.update(error=str(exc),traceback=traceback.format_exc())
    (app_dir()/"self-test.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    return 0 if report["ok"] else 1


def main():
    if "--self-test" in sys.argv:return self_test()
    if not platform_ok():
        print("USB-Display Desktop requires Windows 11 x64.",file=sys.stderr)
        return 1
    import ctypes
    if not ctypes.windll.shell32.IsUserAnAdmin():
        # Normal source launch may ask for elevation. The built EXE already
        # carries a requireAdministrator manifest.
        params="" if getattr(sys,"frozen",False) else subprocess.list2cmdline([str(Path(__file__).resolve())])
        shell=ctypes.windll.shell32.ShellExecuteW
        shell.restype=ctypes.c_void_p
        shell.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_int]
        result=shell(None,"runas",sys.executable,params,str(app_dir()),1)
        if result and result>32:return 0
        root=tk.Tk();root.withdraw()
        messagebox.showerror("USB-Display","Les droits administrateur sont nécessaires pour l'écran virtuel.",parent=root)
        root.destroy();return 1
    from windows_display import dpi_awareness
    dpi_awareness()
    root=tk.Tk();DesktopApp(root);root.mainloop()
    return 0


if __name__=="__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        # pythonw and the windowed EXE have no console. Keep startup errors
        # visible and provide a log instead of silently disappearing.
        import traceback
        from desktop_controller import settings_path
        logpath=settings_path().with_name("startup-error.log")
        try:
            logpath.parent.mkdir(parents=True,exist_ok=True)
            logpath.write_text(traceback.format_exc(),encoding="utf-8")
        except OSError:
            pass
        if "--self-test" not in sys.argv:
            try:
                messagebox.showerror("USB-Display — Erreur de démarrage",f"{exc}\n\nJournal : {logpath}")
            except Exception:
                pass
        sys.exit(1)
