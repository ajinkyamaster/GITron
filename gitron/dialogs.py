"""Neutral ttk dialogs using the application's inherited palette."""
import pathlib
import tkinter as tk
from tkinter import ttk


def _window(parent, title):
    parent = parent or tk._default_root
    owner = parent.winfo_toplevel()
    window = tk.Toplevel(owner, borderwidth=0, highlightthickness=0)
    window.title(title)
    window.transient(owner)
    window.configure(background=owner.cget('background'))
    window.resizable(False, False)
    return window


def _wait(window):
    window.update_idletasks()
    window.wait_visibility()
    window.grab_set()
    window.focus_set()
    window.wait_window()


class MessageBox:
    @staticmethod
    def _show(title, message, *, parent=None, confirm=False, **kwargs):
        window = _window(parent, title)
        result = [False]
        frame = ttk.Frame(window, padding=24)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text=title, style='Title.TLabel').pack(anchor='w', pady=(0, 12))
        ttk.Label(frame, text=message, wraplength=560, justify='left').pack(anchor='w')
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x', pady=(20, 0))
        def finish(value):
            result[0] = value
            window.destroy()
        if confirm:
            ttk.Button(buttons, text='Cancel', command=lambda: finish(False)).pack(side='right')
        ttk.Button(buttons, text='Confirm' if confirm else 'OK', command=lambda: finish(True)).pack(side='right', padx=8)
        window.bind('<Escape>', lambda event: finish(False))
        _wait(window)
        return result[0]
    showinfo = _show
    showwarning = _show
    showerror = _show

    @staticmethod
    def askyesno(title, message, **kwargs):
        return MessageBox._show(title, message, confirm=True, **kwargs)


class SimpleDialog:
    @staticmethod
    def askstring(title, prompt, *, parent=None, initialvalue='', show=None, **kwargs):
        window = _window(parent, title)
        result = [None]
        frame = ttk.Frame(window, padding=24)
        frame.pack()
        ttk.Label(frame, text=prompt, wraplength=560).pack(anchor='w', pady=(0, 12))
        value = tk.StringVar(value=initialvalue)
        entry = ttk.Entry(frame, textvariable=value, width=60, show=show or '')
        entry.pack(fill='x')
        def accept():
            result[0] = value.get()
            window.destroy()
        ttk.Button(frame, text='Save', command=accept).pack(side='right', pady=(16, 0))
        ttk.Button(frame, text='Cancel', command=window.destroy).pack(side='right', padx=8, pady=(16, 0))
        entry.bind('<Return>', lambda event: accept())
        window.bind('<Escape>', lambda event: window.destroy())
        entry.focus_set()
        _wait(window)
        return result[0]

    @staticmethod
    def askinteger(title, prompt, *, minvalue=None, maxvalue=None, **kwargs):
        while True:
            value = SimpleDialog.askstring(title, prompt, **kwargs)
            if value is None:
                return None
            try:
                number = int(value)
                if minvalue is not None and number < minvalue or maxvalue is not None and number > maxvalue:
                    raise ValueError()
                return number
            except ValueError:
                MessageBox.showerror(title, 'Enter a whole number within the allowed range.', parent=kwargs.get('parent'))


class FileDialog:
    @staticmethod
    def _choose(*, parent=None, directory=False, save=False, initialdir=None, initialfile='',
                defaultextension='', filetypes=None, title=None, **kwargs):
        window = _window(parent, title or ('Choose folder' if directory else 'Save file' if save else 'Choose file'))
        window.resizable(True, True)
        window.geometry('760x520')
        frame = ttk.Frame(window, padding=20)
        frame.pack(fill='both', expand=True)
        current = [pathlib.Path(initialdir or pathlib.Path.home()).expanduser()]
        location = tk.StringVar(value=str(current[0]))
        location_entry = ttk.Entry(frame, textvariable=location)
        location_entry.pack(fill='x')
        tree = ttk.Treeview(frame, columns=('kind',), selectmode='browse', show='tree headings')
        tree.heading('#0', text='Name')
        tree.heading('kind', text='Kind')
        tree.column('kind', width=80, stretch=False)
        tree.pack(fill='both', expand=True, pady=12)
        filename = tk.StringVar(value=initialfile)
        if save:
            ttk.Entry(frame, textvariable=filename).pack(fill='x', pady=(0, 12))
        status = tk.StringVar()
        ttk.Label(frame, textvariable=status, style='Muted.TLabel').pack(anchor='w')
        result = ['']
        def refresh(path):
            try:
                path = path.expanduser().resolve()
                children = sorted(path.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
                tree.delete(*tree.get_children())
                tree.insert('', 'end', iid='..', text='..', values=('Parent folder',))
                for child in children:
                    if not directory or child.is_dir():
                        tree.insert('', 'end', iid=child.name, text=child.name, values=('Folder' if child.is_dir() else 'File',))
                current[0] = path
                location.set(str(path))
                status.set('Choose a folder' if directory else 'Select a file or open a folder')
            except OSError as exc:
                status.set(str(exc))
        def choose():
            selection = tree.selection()
            chosen = current[0] / selection[0] if selection else current[0]
            if save:
                chosen = current[0] / filename.get()
                if not filename.get():
                    status.set('Enter a filename')
                    return
                if defaultextension and not chosen.suffix:
                    chosen = chosen.with_suffix(defaultextension)
                if chosen.exists() and not MessageBox.askyesno('Replace file', f'Replace {chosen.name}?', parent=window):
                    return
            elif directory:
                if not chosen.is_dir():
                    return
            elif chosen.is_dir():
                refresh(chosen)
                return
            elif not chosen.is_file():
                status.set('Choose an existing file')
                return
            result[0] = str(chosen.resolve())
            window.destroy()
        def activate(event=None):
            selection = tree.selection()
            if selection:
                chosen = current[0] / selection[0]
                if chosen.is_dir():
                    refresh(chosen)
                elif save:
                    filename.set(chosen.name)
                else:
                    choose()
        location_entry.bind('<Return>', lambda event: refresh(pathlib.Path(location.get())))
        tree.bind('<Double-1>', activate)
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x', pady=(12, 0))
        ttk.Button(buttons, text='Select folder' if directory else 'Save' if save else 'Open', command=choose).pack(side='right')
        ttk.Button(buttons, text='Cancel', command=window.destroy).pack(side='right', padx=8)
        window.bind('<Escape>', lambda event: window.destroy())
        refresh(current[0])
        _wait(window)
        return result[0]

    @staticmethod
    def askopenfilename(**kwargs):
        return FileDialog._choose(**kwargs)

    @staticmethod
    def askdirectory(**kwargs):
        return FileDialog._choose(directory=True, **kwargs)

    @staticmethod
    def asksaveasfilename(**kwargs):
        return FileDialog._choose(save=True, **kwargs)
