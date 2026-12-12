from __future__ import annotations

import os
import secrets
import tkinter as tk
from tkinter import messagebox, ttk

from .config import Layout, launcher_config, write_json_atomic, write_secret
from .errors import LauncherError
from .model import files_valid, model_dir
from .providers import api_provider_name


def first_run_gui(layout: Layout, config: dict) -> dict:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise LauncherError(f"First-run window could not open: {exc}", stage="first_run_gui",
                            hint="Run fish-detector start in a terminal or package tkinter/Tcl.") from exc
    root.title("Fish Detector Setup")
    root.resizable(False, False)
    provider = tk.StringVar(value="openai")
    api_base = tk.StringVar(value=str(config.get("api_base", "http://new-api:3000/v1")))
    model = tk.StringVar(value=str(config.get("embedding_model", "embeddinggemma-2:latest")))
    key = tk.StringVar()
    download = tk.BooleanVar(value=False)
    result: dict | None = None

    frame = ttk.Frame(root, padding=16)
    frame.grid(sticky="nsew")
    ttk.Label(frame, text="Embedding provider").grid(row=0, column=0, sticky="w")
    for row, (value, label) in enumerate((("openai", "OpenAI-compatible endpoint"),
                                           ("ollama", "Existing local Ollama"),
                                           ("embedded", "Self-contained local ONNX int8")), start=1):
        ttk.Radiobutton(frame, text=label, variable=provider, value=value).grid(row=row, column=0, columnspan=2, sticky="w")
    ttk.Label(frame, text="API base").grid(row=4, column=0, sticky="w", pady=(10, 2))
    ttk.Entry(frame, textvariable=api_base, width=52).grid(row=5, column=0, columnspan=2, sticky="ew")
    ttk.Label(frame, text="Embedding model").grid(row=6, column=0, sticky="w", pady=(8, 2))
    ttk.Entry(frame, textvariable=model, width=52).grid(row=7, column=0, columnspan=2, sticky="ew")
    ttk.Label(frame, text="External embedding key (saved privately)").grid(row=8, column=0, sticky="w", pady=(8, 2))
    ttk.Entry(frame, textvariable=key, show="*", width=52).grid(row=9, column=0, columnspan=2, sticky="ew")
    ttk.Checkbutton(frame, text="Download verified 346 MB embedded int8 model", variable=download).grid(row=10, column=0, columnspan=2, sticky="w", pady=(8, 0))
    ttk.Label(frame, text="No provider, model, or API key is silently substituted.", wraplength=420).grid(row=11, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def save():
        nonlocal result
        selected = provider.get()
        values = dict(config)
        values["_launcher_provider"] = selected
        values["launcher_provider"] = selected
        values["embedding_provider"] = api_provider_name(selected)
        if selected == "openai":
            if not key.get() and not os.environ.get("FISH_EMB_KEY"):
                messagebox.showerror("Missing key", "Enter the external embedding key for this endpoint.", parent=root)
                return
            values["api_base"] = api_base.get().strip()
            values["embedding_model"] = model.get().strip()
            if key.get():
                write_secret(layout.embedding_key, key.get())
        elif selected == "ollama":
            values["api_base"] = "http://127.0.0.1:11434/v1"
            values["embedding_model"] = model.get().strip() or "embeddinggemma-2:latest"
            write_secret(layout.embedding_key, secrets.token_urlsafe(24))
        else:
            values["api_base"] = "http://127.0.0.1:8791/v1"
            values["embedding_model"] = "embeddinggemma-2:latest"
            write_secret(layout.embedding_key, secrets.token_urlsafe(24))
            target = model_dir(os.environ, layout.models)
            if not files_valid(target) and not download.get() and not messagebox.askyesno(
                    "Confirm model download", "Download the verified 346 MB int8 model?", parent=root):
                messagebox.showinfo("Setup saved", "Embedded mode is selected. Start again with --download to fetch the model.", parent=root)
            elif not files_valid(target):
                values["_allow_model_download"] = True
        write_json_atomic(layout.config, launcher_config(values))
        result = values
        root.destroy()

    ttk.Button(frame, text="Save and start", command=save).grid(row=12, column=1, sticky="e", pady=(14, 0))
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    try:
        root.mainloop()
    except tk.TclError as exc:
        raise LauncherError(f"First-run window could not open: {exc}", stage="first_run_gui",
                            hint="Run fish-detector start in a terminal or set provider environment variables.") from exc
    if result is None:
        raise LauncherError("First-run setup was cancelled.", stage="first_run_gui",
                            hint="Run fish-detector start again to configure a provider.")
    return result
