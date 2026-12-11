"""Capa de presentación (vista) en Tkinter.

La interfaz nunca habla con las bases de datos: delega en el Orquestador, que corre en un
hilo de fondo y envía eventos a una cola. La ventana consume la cola cada 100 ms con
`after`, así que nunca se congela mientras los agentes trabajan.
"""
from __future__ import annotations

import difflib
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from ..config import EXAMPLES_DIR, OUTPUT_DIR, load_settings
from ..orchestrator import PHASES, Orchestrator

MONO = ("Consolas", 10)
LEVEL_COLORS = {"info": "#1f2937", "success": "#15803d", "warning": "#b45309", "error": "#b91c1c",
                "debug": "#6b7280"}
STATUS_STYLE = {"pending": ("○", "#9ca3af"), "running": ("◐", "#2563eb"), "done": ("●", "#16a34a"),
                "error": ("✕", "#dc2626")}


class MainWindow(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.settings = load_settings()
        self.events: queue.Queue = queue.Queue()
        self.orch = Orchestrator(self.settings, self.events.put)
        self.worker: threading.Thread | None = None
        self.loaded = False

        self.title("Persistencia Políglota con Agentes de IA - Bases de Datos II")
        self.geometry("1320x860")
        self.minsize(1050, 680)
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Big.TLabel", font=("Segoe UI", 20, "bold"))
        style.configure("Treeview", rowheight=22)

        self._build_controls()
        self._build_body()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)
        self._log("Interfaz", "Cargue un script .sql (MySQL o PostgreSQL) para comenzar. "
                  f"Gemini: {'configurado' if self.settings.has_gemini else 'NO configurado (se usará el corrector por reglas)'}")

    # ======================================================== construcción
    def _build_controls(self) -> None:
        top = ttk.Frame(self, padding=(10, 8, 10, 4))
        top.pack(fill="x")
        ttk.Button(top, text="📂 Cargar script .sql", command=self._open_file).pack(side="left")
        self.file_var = tk.StringVar(value="Ningún archivo cargado")
        ttk.Label(top, textvariable=self.file_var, width=42).pack(side="left", padx=8)

        ttk.Label(top, text="Registros por tabla:").pack(side="left", padx=(12, 4))
        self.rows_var = tk.StringVar(value=str(min(10, self.settings.max_rows)))
        vcmd = (self.register(lambda s: s == "" or (s.isdigit() and len(s) <= 5)), "%P")
        self.rows_spin = ttk.Spinbox(top, from_=self.settings.min_rows, to=self.settings.max_rows,
                                     textvariable=self.rows_var, width=7, validate="key", validatecommand=vcmd)
        self.rows_spin.pack(side="left")
        ttk.Label(top, text=f"({self.settings.min_rows}-{self.settings.max_rows})",
                  foreground="#6b7280").pack(side="left", padx=(4, 12))

        self.run_btn = ttk.Button(top, text="▶ Ejecutar flujo completo", style="Accent.TButton",
                                  command=self._run_all)
        self.run_btn.pack(side="left", padx=4)
        ttk.Button(top, text="Verificar contenedores", command=self._check_services).pack(side="left", padx=4)
        ttk.Button(top, text="Carpeta de salidas", command=self._open_outputs).pack(side="left", padx=4)

        phases = ttk.Frame(self, padding=(10, 2))
        phases.pack(fill="x")
        ttk.Label(phases, text="Fases:").pack(side="left", padx=(0, 6))
        self.phase_buttons: list[ttk.Button] = []
        self.phase_marks: list[tk.Label] = []
        for i, (_, title, _) in enumerate(PHASES):
            mark = tk.Label(phases, text="○", fg="#9ca3af", font=("Segoe UI", 12))
            mark.pack(side="left")
            btn = ttk.Button(phases, text=title, command=lambda i=i: self._run_phase(i))
            btn.pack(side="left", padx=(0, 8))
            self.phase_marks.append(mark)
            self.phase_buttons.append(btn)

        prog = ttk.Frame(self, padding=(10, 2, 10, 6))
        prog.pack(fill="x")
        self.progress = ttk.Progressbar(prog, maximum=len(PHASES), length=360)
        self.progress.pack(side="left")
        self.busy = ttk.Progressbar(prog, mode="indeterminate", length=120)
        self.busy.pack(side="left", padx=8)
        self.status_var = tk.StringVar(value="Listo")
        ttk.Label(prog, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).pack(side="left", padx=6)

    def _build_body(self) -> None:
        paned = ttk.PanedWindow(self, orient="vertical")
        paned.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.nb = ttk.Notebook(paned)
        paned.add(self.nb, weight=4)

        console_frame = ttk.LabelFrame(paned, text="Consola de eventos de los agentes (tiempo real)")
        paned.add(console_frame, weight=2)
        self.console = ScrolledText(console_frame, height=10, font=MONO, wrap="word", state="disabled")
        self.console.pack(fill="both", expand=True)
        for level, color in LEVEL_COLORS.items():
            self.console.tag_configure(level, foreground=color)
        self.console.tag_configure("agent", foreground="#7c3aed", font=(MONO[0], MONO[1], "bold"))

        # --- 1. Script original
        f = ttk.Frame(self.nb)
        self.nb.add(f, text="Script original")
        self.original_text = self._text(f)

        # --- 2. Detección
        f = ttk.Frame(self.nb, padding=10)
        self.nb.add(f, text="Detección de dialecto")
        head = ttk.Frame(f)
        head.pack(fill="x")
        ttk.Label(head, text="Motor detectado:").pack(side="left")
        self.dialect_var = tk.StringVar(value="—")
        ttk.Label(head, textvariable=self.dialect_var, style="Big.TLabel").pack(side="left", padx=10)
        self.score_var = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.score_var, font=("Segoe UI", 10)).pack(anchor="w", pady=(4, 8))
        self.hits_tree = self._tree(f, ("motor", "patron", "ocurrencias", "peso", "puntos"),
                                    ("Motor", "Patrón encontrado", "Ocurrencias", "Peso", "Puntos"),
                                    (110, 420, 100, 70, 80))

        # --- 3. Corrección
        f = ttk.Frame(self.nb, padding=4)
        self.nb.add(f, text="Corrección SQL")
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        self.correction_var = tk.StringVar(value="Aún no se ha validado el script")
        ttk.Label(bar, textvariable=self.correction_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Button(bar, text="💾 Guardar SQL corregido...", command=self._save_corrected).pack(side="right")
        ttk.Button(bar, text="⇄ Convertir al otro motor (taller)", command=self._convert_other).pack(side="right", padx=4)
        inner = ttk.Notebook(f)
        inner.pack(fill="both", expand=True, pady=4)
        side = ttk.Frame(inner)
        inner.add(side, text="Original vs. corregido")
        left = ttk.LabelFrame(side, text="Original")
        right = ttk.LabelFrame(side, text="Corregido y validado")
        left.pack(side="left", fill="both", expand=True, padx=(0, 2))
        right.pack(side="left", fill="both", expand=True, padx=(2, 0))
        self.cmp_original = self._text(left)
        self.cmp_corrected = self._text(right)
        df = ttk.Frame(inner)
        inner.add(df, text="Diferencias (diff)")
        self.diff_text = self._text(df)
        self.diff_text.tag_configure("add", foreground="#15803d", background="#ecfdf5")
        self.diff_text.tag_configure("del", foreground="#b91c1c", background="#fef2f2")
        self.diff_text.tag_configure("hdr", foreground="#1d4ed8")
        it = ttk.Frame(inner)
        inner.add(it, text="Iteraciones del agente")
        self.iter_text = self._text(it, wrap="word")

        # --- 4. Esquema
        f = ttk.Frame(self.nb, padding=4)
        self.nb.add(f, text="Esquema verificado")
        self.schema_var = tk.StringVar(value="Leído desde information_schema del motor real")
        ttk.Label(f, textvariable=self.schema_var, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.schema_tree = self._tree(f, ("tipo", "nulo", "pk", "fk", "extra"),
                                      ("Tipo", "Nulo", "PK", "FK →", "Restricciones / extra"),
                                      (170, 60, 50, 220, 380), tree_col=("Tabla / columna", 240))

        # --- 5. Poblado
        f = ttk.Frame(self.nb, padding=4)
        self.nb.add(f, text="Poblado")
        self.pop_var = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.pop_var, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.pop_tree = self._tree(f, ("tabla", "sol", "ins", "ver", "rep", "estado"),
                                   ("Tabla (orden topológico)", "Solicitados", "Insertados", "COUNT(*) real",
                                    "Reparaciones", "Estado"), (240, 90, 90, 110, 260, 90))

        # --- 6-8. NoSQL
        self.nosql_views = {}
        for key, title in (("mongodb", "MongoDB"), ("cassandra", "Cassandra"), ("neo4j", "Neo4j")):
            self.nosql_views[key] = self._nosql_tab(title, key)

    def _nosql_tab(self, title: str, key: str) -> dict:
        f = ttk.Frame(self.nb, padding=4)
        self.nb.add(f, text=title)
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        status = tk.StringVar(value=f"Pendiente: migración a {title}")
        ttk.Label(bar, textvariable=status, font=("Segoe UI", 10, "bold")).pack(side="left")
        if key == "neo4j":
            ttk.Button(bar, text="Abrir Neo4j Browser",
                       command=lambda: webbrowser.open("http://localhost:7474")).pack(side="right")
        paned = ttk.PanedWindow(f, orient="vertical")
        paned.pack(fill="both", expand=True)
        top = ttk.Frame(paned)
        paned.add(top, weight=1)
        tree = self._tree(top, ("nombre", "tipo", "registros", "detalle"),
                          ("Nombre", "Tipo", "Registros verificados", "Detalle"), (230, 100, 140, 620))
        inner = ttk.Notebook(paned)
        paned.add(inner, weight=2)
        views = {"status": status, "tree": tree}
        for k, label in (("just", "Justificación del agente"), ("sample", "Muestra / consultas"),
                         ("artifact", "Modelo generado")):
            fr = ttk.Frame(inner)
            inner.add(fr, text=label)
            views[k] = self._text(fr, wrap="word" if k == "just" else "none")
        return views

    def _text(self, parent, wrap: str = "none") -> ScrolledText:
        t = ScrolledText(parent, font=MONO, wrap=wrap, undo=False)
        t.pack(fill="both", expand=True)
        return t

    def _tree(self, parent, cols, headings, widths, tree_col=None) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        show = "tree headings" if tree_col else "headings"
        tree = ttk.Treeview(frame, columns=cols, show=show)
        if tree_col:
            tree.heading("#0", text=tree_col[0])
            tree.column("#0", width=tree_col[1], stretch=False)
        for c, h, w in zip(cols, headings, widths):
            tree.heading(c, text=h)
            tree.column(c, width=w, stretch=c == cols[-1])
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("ok", foreground="#15803d")
        tree.tag_configure("bad", foreground="#b91c1c")
        tree.tag_configure("table", font=("Segoe UI", 10, "bold"))
        return tree

    # ============================================================ acciones
    def _open_file(self) -> None:
        if self._busy():
            return
        initial = EXAMPLES_DIR if EXAMPLES_DIR.exists() else Path.home()
        path = filedialog.askopenfilename(title="Seleccione un script SQL", initialdir=initial,
                                          filetypes=[("Scripts SQL", "*.sql"), ("Todos", "*.*")])
        if not path:
            return
        raw = Path(path).read_bytes()
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                sql = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        self.file_var.set(Path(path).name)
        self.orch.load(sql, Path(path).name, self._rows(silent=True) or 10)
        self.loaded = True
        self._reset_views()
        self._set_text(self.original_text, sql)
        self._set_text(self.cmp_original, sql)
        self.nb.select(0)
        self._log("Interfaz", f"Script cargado: {Path(path).name} ({len(sql.splitlines())} líneas)")

    def _rows(self, silent: bool = False) -> int | None:
        try:
            n = int(self.rows_var.get())
        except ValueError:
            n = None
        if n is None or not (self.settings.min_rows <= n <= self.settings.max_rows):
            if not silent:
                messagebox.showerror("Cantidad inválida",
                                     f"Indique un número entre {self.settings.min_rows} y {self.settings.max_rows}.")
            return None
        return n

    def _prepare_run(self) -> bool:
        if self._busy():
            return False
        if not self.loaded:
            messagebox.showwarning("Sin script", "Primero cargue un script .sql")
            return False
        n = self._rows()
        if n is None:
            return False
        try:
            self.orch.set_rows(n)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Cantidad inválida", str(exc))
            return False
        return True

    def _run_all(self) -> None:
        if self._prepare_run():
            for i in range(len(PHASES)):
                self._mark(i, "pending")
            self.progress["value"] = 0
            self._start(self.orch.run_all)

    def _run_phase(self, index: int) -> None:
        if self._prepare_run():
            self._start(lambda: self.orch.run_phase(index))

    def _check_services(self) -> None:
        if self._busy():
            return
        self.status_var.set("Verificando contenedores...")

        def job():
            self.events.put({"type": "services", "data": self.orch.check_services()})

        self._start(job)

    def _start(self, fn) -> None:
        self._set_busy(True)

        def wrapper():
            started = time.time()
            try:
                fn()
            finally:
                self.events.put({"type": "done", "elapsed": time.time() - started})

        self.worker = threading.Thread(target=wrapper, daemon=True)
        self.worker.start()

    def _busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def _set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        for b in self.phase_buttons + [self.run_btn]:
            b.configure(state=state)
        self.rows_spin.configure(state=state)
        if busy:
            self.busy.start(12)
        else:
            self.busy.stop()

    def _save_corrected(self) -> None:
        corr = self.orch.state.correction
        if corr is None:
            messagebox.showinfo("Sin corrección", "Ejecute primero la fase 1.")
            return
        stem = Path(self.orch.state.source_name or "script").stem
        path = filedialog.asksaveasfilename(defaultextension=".sql", initialfile=f"{stem}_corregido.sql",
                                            filetypes=[("Scripts SQL", "*.sql")])
        if path:
            Path(path).write_text(corr.corrected, encoding="utf-8")
            self._log("Interfaz", f"SQL corregido guardado en {path}", "success")

    def _convert_other(self) -> None:
        """Función heredada del Taller de agentes: transpila el SQL corregido al otro motor con sqlglot."""
        from ..agents import revisor_taller as taller

        corr = self.orch.state.correction
        if corr is None:
            messagebox.showinfo("Sin corrección", "Ejecute primero la fase 1.")
            return
        origin = corr.dialect
        target = "postgres" if origin == "mysql" else "mysql"
        try:
            converted = taller.formatear_sql(corr.corrected, origin, target)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Conversión", f"sqlglot no pudo convertir el script: {exc}")
            return
        names = {"mysql": "MySQL", "postgres": "PostgreSQL"}
        win = tk.Toplevel(self)
        win.title(f"Conversión {names[origin]} -> {names[target]} (revisor del Taller de agentes)")
        win.geometry("900x620")
        ttk.Label(win, padding=6, wraplength=860, text=(
            "Transpilado con formatear_sql() del Taller de agentes (sqlglot). La conversión de DDL "
            "no es perfecta (por ejemplo ENGINE, UNSIGNED o SERIAL): revise el resultado.")).pack(fill="x")
        box = self._text(win)
        self._set_text(box, converted)
        self._log("Interfaz", f"Script convertido de {names[origin]} a {names[target]} con el revisor del taller")

    def _open_outputs(self) -> None:
        folder = self.orch.state.output_dir or OUTPUT_DIR
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(folder)  # noqa: S606
        else:
            webbrowser.open(folder.as_uri())

    def _on_close(self) -> None:
        if self._busy() and not messagebox.askyesno("Salir", "Hay un proceso en ejecución. ¿Salir de todos modos?"):
            return
        self.orch.close()
        self.destroy()

    # ========================================================= eventos
    def _poll(self) -> None:
        try:
            for _ in range(200):
                ev = self.events.get_nowait()
                self._handle(ev)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _handle(self, ev: dict) -> None:
        kind = ev.get("type")
        if kind == "log":
            self._log(ev["agent"], ev["msg"], ev.get("level", "info"))
        elif kind == "phase":
            i, status = ev["index"], ev["status"]
            self._mark(i, status)
            if status == "running":
                self.status_var.set(f"Trabajando: {ev['agent']} — {ev['title']}")
            elif status == "done":
                self.progress["value"] = sum(1 for k, *_ in PHASES if k in self.orch.state.completed)
                self.status_var.set(f"Completado: {ev['title']}")
            else:
                self.status_var.set(f"Error en {ev['title']}")
                messagebox.showerror(ev["title"], ev.get("message", "Error"))
        elif kind == "result":
            getattr(self, f"_show_{ev['key']}")(ev["data"])
        elif kind == "services":
            lines = [f"{'✔' if ok else '✘'} {name}: {info}" for name, ok, info in ev["data"]]
            for line in lines:
                self._log("Verificación", line, "success" if line.startswith("✔") else "error")
            messagebox.showinfo("Estado de los servicios", "\n".join(lines))
            self.status_var.set("Listo")
        elif kind == "done":
            self._set_busy(False)
            self._log("Interfaz", f"Proceso terminado en {ev['elapsed']:.1f} s", "debug")

    # ============================================================ vistas
    def _show_deteccion_dialecto(self, d: dict) -> None:
        self.dialect_var.set(d["engine_label"])
        s = d["scores"]
        self.score_var.set(f"Puntaje MySQL: {s['mysql']}   |   Puntaje PostgreSQL: {s['postgres']}   |   "
                           f"Confianza: {d['confidence']:.0%}   |   Método: {d['method']}")
        t = d.get("taller") or {}
        if t:
            self.score_var.set(self.score_var.get() + (
                f"\nRevisor base del Taller de agentes: {'MySQL' if t['dialecto'] == 'mysql' else 'PostgreSQL'} "
                f"({t['puntos_mysql']} contra {t['puntos_postgres']})"))
        self.hits_tree.delete(*self.hits_tree.get_children())
        for h in d["hits"]:
            self.hits_tree.insert("", "end", values=("MySQL" if h["engine"] == "mysql" else "PostgreSQL",
                                                     h["description"], h["count"], h["weight"], h["points"]),
                                  tags=("ok" if h["engine"] == d["dialect"] else "bad",))
        self.nb.select(1)

    def _show_deteccion(self, c: dict) -> None:
        n_it = len(c["iterations"])
        by = ", ".join(dict.fromkeys(c["corrected_by"])) or "sin correcciones necesarias"
        self.correction_var.set(f"✔ Script validado en Docker con ROLLBACK tras {n_it} iteración(es) — "
                                f"corregido por: {by}")
        self._set_text(self.cmp_original, c["original"])
        self._set_text(self.cmp_corrected, c["corrected"])
        self.diff_text.configure(state="normal")
        self.diff_text.delete("1.0", "end")
        diff = list(difflib.unified_diff(c["original"].splitlines(), c["corrected"].splitlines(),
                                         "original.sql", "corregido.sql", lineterm=""))
        for line in diff or ["(sin diferencias)"]:
            tag = "hdr" if line.startswith(("@@", "---", "+++")) else "add" if line.startswith("+") \
                else "del" if line.startswith("-") else ""
            self.diff_text.insert("end", line + "\n", tag)
        lines = []
        for note in c["notes"]:
            lines.append(f"[saneamiento] {note}")
        for it in c["iterations"]:
            lines.append(f"\n=== Iteración {it['number']} ===")
            lines.append(f"Validación estática (sqlglot + semántica): {len(it['static_errors'])} hallazgo(s)")
            lines += [f"   - {e}" for e in it["static_errors"]]
            lines.append(f"Ejecución real en Docker (transacción + ROLLBACK): {len(it['engine_errors'])} error(es)")
            lines += [f"   - {e}" for e in it["engine_errors"]]
            lines.append(f"Acción: {it['action']}")
        for w in c["warnings"]:
            lines.append(f"[advertencia] {w}")
        self._set_text(self.iter_text, "\n".join(lines))
        self.nb.select(2)

    def _show_inspeccion(self, data: dict) -> None:
        schema = data["schema"]
        tree = self.schema_tree
        tree.delete(*tree.get_children())
        n_fk = 0
        for name in [r["tabla"] for r in data["summary"]]:
            t = schema["tables"][name]
            fk_map = {}
            for fk in t["foreign_keys"]:
                n_fk += 1
                for col, rc in zip(fk["columns"], fk["ref_columns"]):
                    fk_map[col] = f"{fk['ref_table']}.{rc} ({fk['on_delete']})"
            uniques = {c for u in t["uniques"] for c in u["columns"]}
            node = tree.insert("", "end", text=name, open=True, tags=("table",),
                               values=(f"{len(t['columns'])} columnas", "", "", "",
                                       "CHECK: " + "; ".join(ck["clause"] for ck in t["checks"]) if t["checks"] else ""))
            for col in t["columns"]:
                extra = []
                if col["auto_increment"]:
                    extra.append("autoincremental")
                if col["name"] in uniques:
                    extra.append("UNIQUE")
                if col["enum_values"]:
                    extra.append("valores: " + ", ".join(col["enum_values"]))
                if col["default"]:
                    extra.append(f"default {col['default']}")
                tree.insert(node, "end", text=col["name"],
                            values=(col["column_type"], "sí" if col["nullable"] else "no",
                                    "🔑" if col["name"] in t["primary_key"] else "",
                                    fk_map.get(col["name"], ""), "; ".join(extra)))
        skipped = len(data["skipped_dml"])
        self.schema_var.set(f"{len(schema['tables'])} tablas y {n_fk} llaves foráneas verificadas en "
                            f"information_schema ({schema['database']})"
                            + (f" — {skipped} sentencias DML del script omitidas" if skipped else ""))
        self.nb.select(3)

    def _show_poblado(self, d: dict) -> None:
        tree = self.pop_tree
        tree.delete(*tree.get_children())
        for t in d["tables"]:
            reps = ", ".join(f"{k}: {v}" for k, v in t["repairs_by_kind"].items()) or "0"
            if t["llm_rows"]:
                reps += f" (+{t['llm_rows']} con Gemini)"
            if t["deferred_updates"]:
                reps += f" | {t['deferred_updates']} FK diferidas"
            tree.insert("", "end", values=(t["table"], t["requested"], t["inserted"], t["verified"], reps,
                                           "✔ exacto" if t["ok"] else "✘ incompleto"),
                        tags=("ok" if t["ok"] else "bad",))
        self.pop_var.set(f"{d['total']} registros verificados con COUNT(*) — "
                         f"{d['requested_per_table']} por tabla — "
                         f"{'integridad referencial OK' if d['ok'] else 'hay tablas incompletas'}")
        self.nb.select(4)

    def _show_nosql(self, key: str, res) -> None:
        v = self.nosql_views[key]
        v["tree"].delete(*v["tree"].get_children())
        for row in res.summary:
            v["tree"].insert("", "end", values=(row["nombre"], row["tipo"], row["registros"], row["detalle"]))
        v["status"].set(f"{'✔' if res.verified else '⚠'} {res.engine}: {len(res.summary)} estructuras creadas y "
                        f"verificadas ({res.mode})")
        just = "DECISIONES DEL AGENTE\n" + "\n".join(f"• {j}" for j in res.justification)
        if res.llm_comment:
            just += "\n\nJUSTIFICACIÓN REDACTADA POR GEMINI\n" + res.llm_comment
        self._set_text(v["just"], just)
        self._set_text(v["sample"], res.sample)
        artifact = res.artifact if len(res.artifact) < 400_000 else res.artifact[:400_000] + "\n... (truncado)"
        self._set_text(v["artifact"], artifact)
        self.nb.select(list(self.nosql_views).index(key) + 5)

    def _show_mongodb(self, res) -> None:
        self._show_nosql("mongodb", res)

    def _show_cassandra(self, res) -> None:
        self._show_nosql("cassandra", res)

    def _show_neo4j(self, res) -> None:
        self._show_nosql("neo4j", res)

    # ============================================================ apoyo
    def _mark(self, index: int, status: str) -> None:
        symbol, color = STATUS_STYLE[status]
        self.phase_marks[index].configure(text=symbol, fg=color)

    def _set_text(self, widget: ScrolledText, text: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)

    def _reset_views(self) -> None:
        for i in range(len(PHASES)):
            self._mark(i, "pending")
        self.progress["value"] = 0
        self.dialect_var.set("—")
        self.score_var.set("")
        self.correction_var.set("Aún no se ha validado el script")
        for tree in (self.hits_tree, self.schema_tree, self.pop_tree):
            tree.delete(*tree.get_children())
        for w in (self.cmp_corrected, self.diff_text, self.iter_text):
            self._set_text(w, "")
        for title, v in zip(("MongoDB", "Cassandra", "Neo4j"), self.nosql_views.values()):
            v["tree"].delete(*v["tree"].get_children())
            v["status"].set(f"Pendiente: migración a {title}")
            for k in ("just", "sample", "artifact"):
                self._set_text(v[k], "")

    def _log(self, agent: str, msg: str, level: str = "info") -> None:
        c = self.console
        c.configure(state="normal")
        c.insert("end", time.strftime("%H:%M:%S "), "debug")
        c.insert("end", f"[{agent}] ", "agent")
        c.insert("end", msg + "\n", level if level in LEVEL_COLORS else "info")
        c.see("end")
        c.configure(state="disabled")


def main() -> None:
    app = MainWindow()
    app.mainloop()
