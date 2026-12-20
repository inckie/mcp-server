import tkinter as tk
from tkinter import ttk
import json
import threading
import webbrowser
from pathlib import Path
from mcp_host.host import MCPHost
from mcp_host import tray as tray_module
from mcp_host.tray import TrayIcon, make_icon_image


SETTINGS_PATH = Path.home() / ".mcp_host" / "ui_settings.json"

LIGHT_PALETTE = {
    "bg": "#dcdad5", "fg": "#000000", "field_bg": "#ffffff",
    "button_bg": "#dcdad5", "button_active": "#ececec", "disabled_fg": "#999999",
    "select_bg": "#4a6984", "select_fg": "#ffffff", "border": "#9e9a91",
    "trough": "#c3c3bf", "indicator_bg": "#ffffff",
}
DARK_PALETTE = {
    "bg": "#2b2b2b", "fg": "#e0e0e0", "field_bg": "#1e1e1e",
    "button_bg": "#3c3f41", "button_active": "#4c5052", "disabled_fg": "#777777",
    "select_bg": "#3d6a99", "select_fg": "#ffffff", "border": "#555555",
    "trough": "#232323", "indicator_bg": "#1e1e1e",
}


def load_ui_settings() -> dict:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_ui_settings(settings: dict) -> None:
    try:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_PATH.write_text(json.dumps(settings), encoding="utf-8")
    except Exception:
        pass


class MCPHostUI:
    def __init__(self, host: MCPHost) -> None:
        self.host = host
        self.root = tk.Tk()
        self.root.title("MCP Host Control Panel")
        self.root.geometry("900x550")
        
        self.selected_plugin = None
        self.selected_tool = None
        
        self.dark_mode_var = tk.BooleanVar(value=bool(load_ui_settings().get("dark_mode", False)))
        self.setup_ui()
        self.apply_theme(self.dark_mode_var.get())
        # Minimize hides to the tray where supported (not macOS); closing the
        # window still quits, and must also stop the tray icon's thread.
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.tray = TrayIcon(
            self.root,
            "mcp-host",
            "MCP Host",
            make_icon_image("M", (40, 110, 200)),
            on_quit=self.quit,
            extra_items=self._tray_menu_items,
        )
        self._tray_web_ready = False
        self.refresh_data()

    def _tray_menu_items(self) -> list:
        # Runs on the tray thread; webbrowser.open does not touch Tk.
        pystray = tray_module.pystray
        return [
            pystray.MenuItem(
                "Open Web Dashboard",
                lambda: self.open_web_dashboard(),
                enabled=lambda item: bool(self.host.web_base_url),
            ),
        ]

    def setup_ui(self) -> None:
        # Use standard theme style
        style = ttk.Style()
        style.theme_use("clam")
        
        # Paned Window
        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # Left Pane (Plugins List)
        left_frame = ttk.LabelFrame(paned, text="Plugins")
        paned.add(left_frame, weight=1)
        
        self.plugin_listbox = tk.Listbox(left_frame, exportselection=False)
        self.plugin_listbox.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.plugin_listbox.bind("<<ListboxSelect>>", self.on_plugin_select)
        
        self.plugin_enabled_var = tk.BooleanVar()
        self.plugin_enabled_check = ttk.Checkbutton(
            left_frame, text="Plugin Enabled", variable=self.plugin_enabled_var, command=self.toggle_plugin
        )
        self.plugin_enabled_check.pack(anchor=tk.W, padx=5, pady=2)
        
        self.plugin_calls_label = ttk.Label(left_frame, text="Total Calls: 0")
        self.plugin_calls_label.pack(anchor=tk.W, padx=5, pady=2)

        self.retry_button = ttk.Button(left_frame, text="Retry Connection", command=self.retry_connection)
        # Hidden by default, packed when broken plugin is selected
        
        self.rescan_button = ttk.Button(left_frame, text="Rescan Config", command=self.rescan_config)
        self.rescan_button.pack(anchor=tk.W, padx=5, pady=2)

        self.web_button = ttk.Button(left_frame, text="Open Web Dashboard", command=self.open_web_dashboard, state=tk.DISABLED)
        self.web_button.pack(anchor=tk.W, padx=5, pady=2)

        self.dark_mode_check = ttk.Checkbutton(
            left_frame, text="Dark mode", variable=self.dark_mode_var, command=self.toggle_dark_mode
        )
        self.dark_mode_check.pack(anchor=tk.W, padx=5, pady=2)
        
        # Middle Pane (Tools List)
        middle_frame = ttk.LabelFrame(paned, text="Tools")
        paned.add(middle_frame, weight=1)
        
        self.tool_listbox = tk.Listbox(middle_frame, exportselection=False)
        self.tool_listbox.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.tool_listbox.bind("<<ListboxSelect>>", self.on_tool_select)
        
        # Right Pane (Tool Details)
        right_frame = ttk.LabelFrame(paned, text="Tool Details")
        paned.add(right_frame, weight=2)
        
        self.tool_name_label = ttk.Label(right_frame, text="Select a tool...", font=("Arial", 12, "bold"))
        self.tool_name_label.pack(anchor=tk.W, padx=10, pady=5)
        
        self.tool_enabled_var = tk.BooleanVar()
        self.tool_enabled_check = ttk.Checkbutton(
            right_frame, text="Tool Enabled", variable=self.tool_enabled_var, command=self.toggle_tool
        )
        self.tool_enabled_check.pack(anchor=tk.W, padx=10, pady=2)
        
        self.tool_calls_label = ttk.Label(right_frame, text="Calls: 0")
        self.tool_calls_label.pack(anchor=tk.W, padx=10, pady=2)
        
        self.tool_desc_label = ttk.Label(right_frame, text="Description: ", wraplength=350)
        self.tool_desc_label.pack(anchor=tk.W, padx=10, pady=5)
        
        ttk.Label(right_frame, text="Input Schema:").pack(anchor=tk.W, padx=10, pady=2)
        
        schema_frame = ttk.Frame(right_frame)
        schema_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        
        self.schema_text = tk.Text(schema_frame, height=15, width=40, wrap=tk.WORD)
        self.schema_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.schema_text.config(state=tk.DISABLED)
        
        scroll = ttk.Scrollbar(schema_frame, command=self.schema_text.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.schema_text.config(yscrollcommand=scroll.set)
        
        # Initial populate
        self.update_plugin_listbox()

    def toggle_dark_mode(self) -> None:
        dark = self.dark_mode_var.get()
        self.apply_theme(dark)
        settings = load_ui_settings()
        settings["dark_mode"] = dark
        save_ui_settings(settings)

    def apply_theme(self, dark: bool) -> None:
        c = DARK_PALETTE if dark else LIGHT_PALETTE
        style = ttk.Style()
        self.root.configure(bg=c["bg"])
        style.configure(".", background=c["bg"], foreground=c["fg"],
                        bordercolor=c["border"], troughcolor=c["trough"],
                        fieldbackground=c["field_bg"])
        style.configure("TFrame", background=c["bg"])
        style.configure("TLabel", background=c["bg"], foreground=c["fg"])
        style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
        style.configure("TLabelframe.Label", background=c["bg"], foreground=c["fg"])
        style.configure("TButton", background=c["button_bg"], foreground=c["fg"],
                        bordercolor=c["border"])
        style.map("TButton",
                  background=[("disabled", c["bg"]), ("pressed", c["button_active"]), ("active", c["button_active"])],
                  foreground=[("disabled", c["disabled_fg"])])
        style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"],
                        indicatorbackground=c["indicator_bg"], indicatorforeground=c["fg"])
        style.map("TCheckbutton",
                  background=[("active", c["bg"])],
                  foreground=[("disabled", c["disabled_fg"])],
                  indicatorbackground=[("disabled", c["bg"]), ("pressed", c["indicator_bg"])])
        style.configure("TPanedwindow", background=c["bg"])
        style.configure("Sash", background=c["bg"], bordercolor=c["border"])
        style.configure("TScrollbar", background=c["button_bg"], troughcolor=c["trough"],
                        bordercolor=c["border"], arrowcolor=c["fg"])
        style.map("TScrollbar", background=[("active", c["button_active"])])
        for lb in (self.plugin_listbox, self.tool_listbox):
            lb.config(bg=c["field_bg"], fg=c["fg"], selectbackground=c["select_bg"],
                      selectforeground=c["select_fg"], highlightbackground=c["bg"],
                      highlightcolor=c["select_bg"])
        self.schema_text.config(bg=c["field_bg"], fg=c["fg"], insertbackground=c["fg"],
                                selectbackground=c["select_bg"], selectforeground=c["select_fg"],
                                highlightbackground=c["bg"])

    def update_plugin_listbox(self) -> None:
        plugins = self.host.get_all_registered_plugins()
        self.plugin_listbox.delete(0, tk.END)
        for p in plugins:
            if self.host.is_plugin_pending(p):
                icon = "⏳"
                calls_str = "N/A"
            elif self.host.is_plugin_broken(p):
                icon = "❌"
                calls_str = "N/A"
            else:
                icon = "🟢" if self.host.is_plugin_enabled(p) else "🔴"
                calls_str = str(self.host.get_plugin_call_count(p))
            self.plugin_listbox.insert(tk.END, f"{icon} {p} (calls: {calls_str})")
            
    def update_tool_listbox(self) -> None:
        if not self.selected_plugin or self.host.is_plugin_pending(self.selected_plugin) or self.host.is_plugin_broken(self.selected_plugin):
            self.tool_listbox.delete(0, tk.END)
            return
        tools = self.host.get_all_registered_capabilities(self.selected_plugin)
        self.tool_listbox.delete(0, tk.END)
        for t in tools:
            icon = "🟢" if self.host.is_capability_enabled(self.selected_plugin, t) else "🔴"
            calls = self.host.get_capability_call_count(self.selected_plugin, t)
            self.tool_listbox.insert(tk.END, f"{icon} {t} (calls: {calls})")

    def on_plugin_select(self, event: any) -> None:
        selection = self.plugin_listbox.curselection()
        if not selection:
            return
        index = selection[0]
        plugins = self.host.get_all_registered_plugins()
        self.selected_plugin = plugins[index]
        self.selected_tool = None
        
        is_pending = self.host.is_plugin_pending(self.selected_plugin)
        is_broken = self.host.is_plugin_broken(self.selected_plugin)
        
        if is_pending:
            self.plugin_enabled_check.config(state=tk.DISABLED)
            self.retry_button.pack_forget()
            self.plugin_calls_label.config(text="Total Calls: N/A")
        elif is_broken:
            self.plugin_enabled_check.config(state=tk.DISABLED)
            self.retry_button.pack(anchor=tk.W, padx=5, pady=2)
            self.plugin_calls_label.config(text="Total Calls: N/A")
        else:
            self.plugin_enabled_check.config(state=tk.NORMAL)
            self.retry_button.pack_forget()
            self.plugin_enabled_var.set(self.host.is_plugin_enabled(self.selected_plugin))
            self.plugin_calls_label.config(text=f"Total Calls: {self.host.get_plugin_call_count(self.selected_plugin)}")
            
        self.update_tool_listbox()
        self.clear_tool_details()

    def on_tool_select(self, event: any) -> None:
        selection = self.tool_listbox.curselection()
        if not selection:
            return
        index = selection[0]
        tools = self.host.get_all_registered_capabilities(self.selected_plugin)
        self.selected_tool = tools[index]
        
        self.update_tool_details()

    def update_tool_details(self) -> None:
        if not self.selected_plugin or not self.selected_tool:
            self.clear_tool_details()
            return
        
        p = self.selected_plugin
        t = self.selected_tool
        
        self.tool_name_label.config(text=f"{p}.{t}")
        self.tool_enabled_var.set(self.host.is_capability_enabled(p, t))
        self.tool_calls_label.config(text=f"Calls: {self.host.get_capability_call_count(p, t)}")
        
        try:
            handler = self.host.get_capability_handler(p, t)
            desc = getattr(handler, "__doc__", "") or "No description provided."
            self.tool_desc_label.config(text=f"Description: {desc.strip()}")
            
            from mcp_host.schema_utils import schema_from_handler
            schema = schema_from_handler(handler)
            schema_json = json.dumps(schema, indent=2)
        except Exception as e:
            desc = f"Error loading capability: {e}"
            self.tool_desc_label.config(text=f"Description: {desc}")
            schema_json = "{}"

        self.schema_text.config(state=tk.NORMAL)
        self.schema_text.delete("1.0", tk.END)
        self.schema_text.insert("1.0", schema_json)
        self.schema_text.config(state=tk.DISABLED)

    def clear_tool_details(self) -> None:
        self.tool_name_label.config(text="Select a tool...")
        self.tool_enabled_var.set(False)
        self.tool_calls_label.config(text="Calls: 0")
        self.tool_desc_label.config(text="Description: ")
        self.schema_text.config(state=tk.NORMAL)
        self.schema_text.delete("1.0", tk.END)
        self.schema_text.config(state=tk.DISABLED)

    def toggle_plugin(self) -> None:
        if not self.selected_plugin or self.host.is_plugin_pending(self.selected_plugin) or self.host.is_plugin_broken(self.selected_plugin):
            return
        enabled = self.plugin_enabled_var.get()
        if enabled:
            self.host.enable_plugin(self.selected_plugin)
        else:
            self.host.disable_plugin(self.selected_plugin)
        self.update_plugin_listbox()
        self.update_tool_listbox()

    def toggle_tool(self) -> None:
        if not self.selected_plugin or not self.selected_tool:
            return
        enabled = self.tool_enabled_var.get()
        if enabled:
            self.host.enable_capability(self.selected_plugin, self.selected_tool)
        else:
            self.host.disable_capability(self.selected_plugin, self.selected_tool)
        self.update_tool_listbox()

    def retry_connection(self) -> None:
        plugin_name = self.selected_plugin
        if not plugin_name:
            return
        
        config = self.host.get_broken_plugin_config(plugin_name)
        if not config:
            return
            
        self.retry_button.config(state=tk.DISABLED)
        self.plugin_calls_label.config(text="Retrying...")
        
        def attempt():
            from mcp_host.mcp_client import retry_connect_server
            success = retry_connect_server(self.host, plugin_name, config)
            self.root.after(0, lambda: self.on_retry_complete(success, plugin_name))
            
        threading.Thread(target=attempt, daemon=True).start()

    def on_retry_complete(self, success: bool, plugin_name: str | None = None) -> None:
        self.retry_button.config(state=tk.NORMAL)
        if plugin_name is not None and self.selected_plugin != plugin_name:
            return
        if success:
            self.on_plugin_select(None)
        else:
            self.plugin_calls_label.config(text="Retry failed.")

    def rescan_config(self) -> None:
        self.rescan_button.config(state=tk.DISABLED)
        
        def attempt():
            try:
                self.host.rescan()
            finally:
                self.root.after(0, lambda: self.rescan_button.config(state=tk.NORMAL))
                
        threading.Thread(target=attempt, daemon=True).start()

    def open_web_dashboard(self) -> None:
        url = self.host.web_base_url
        if url:
            webbrowser.open(url)

    def refresh_data(self) -> None:
        web_ready = bool(self.host.web_base_url)
        self.web_button.config(state=tk.NORMAL if web_ready else tk.DISABLED)
        if web_ready != self._tray_web_ready:
            # Windows builds the tray menu once; rebuild it so the
            # dashboard item's enabled state follows the server.
            self._tray_web_ready = web_ready
            self.tray.update_menu()
        # Remember selections
        p_sel = self.plugin_listbox.curselection()
        t_sel = self.tool_listbox.curselection()
        
        self.update_plugin_listbox()
        if p_sel and p_sel[0] < self.plugin_listbox.size():
            self.plugin_listbox.select_set(p_sel[0])
            self.update_tool_listbox()
            if t_sel and t_sel[0] < self.tool_listbox.size():
                self.tool_listbox.select_set(t_sel[0])
                
        # Update labels
        if self.selected_plugin:
            if self.host.is_plugin_pending(self.selected_plugin):
                self.plugin_calls_label.config(text="Total Calls: N/A")
            elif self.host.is_plugin_broken(self.selected_plugin):
                # Only overwrite if not currently retrying
                if self.plugin_calls_label.cget("text") not in ("Retrying...", "Retry failed."):
                    self.plugin_calls_label.config(text="Total Calls: N/A")
            else:
                self.plugin_calls_label.config(text=f"Total Calls: {self.host.get_plugin_call_count(self.selected_plugin)}")
                
        if self.selected_plugin and self.selected_tool:
            self.tool_calls_label.config(text=f"Calls: {self.host.get_capability_call_count(self.selected_plugin, self.selected_tool)}")

        if self.tray.available:
            plugins = self.host.get_all_registered_plugins()
            broken = sum(1 for p in plugins if self.host.is_plugin_broken(p))
            status = f"{len(plugins)} plugins" + (f", {broken} broken" if broken else "")
            self.tray.set_title(f"MCP Host - {status}")

        self.root.after(500, self.refresh_data)

    def quit(self) -> None:
        self.tray.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def run_ui(host: MCPHost) -> None:
    MCPHostUI(host).run()
