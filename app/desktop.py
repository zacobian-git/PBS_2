"""
The installed Windows app: a small window that shows the shop's app is running.

The billing screens open in the browser. Closing this window stops the app.
"""

import ctypes
import os
import sys
import threading
import webbrowser

from . import backup
from .database import get_data_dir
from .errors import BusinessError
from .main import prepare, run_server
from .version import VERSION

TITLE = 'Prakash Business System'
MUTEX = 'PrakashBusinessSystem'  # the installer looks for this name too
ALREADY_EXISTS = 183
MAX_LOG_BYTES = 2_000_000


def _open_log():
    """The app has no console, so messages go to app.log in the data folder."""
    path = os.path.join(get_data_dir(), 'app.log')
    big = os.path.exists(path) and os.path.getsize(path) > MAX_LOG_BYTES
    sys.stdout = sys.stderr = open(path, 'w' if big else 'a', encoding='utf-8', buffering=1)


def _address_file():
    return os.path.join(get_data_dir(), 'address.txt')


def _open_running_app():
    try:
        with open(_address_file()) as f:
            webbrowser.open(f.read().strip())
    except FileNotFoundError:
        pass  # it is just starting and opens the browser itself


def main():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    mutex = kernel.CreateMutexW(None, False, MUTEX)  # held until the app ends
    if mutex and ctypes.get_last_error() == ALREADY_EXISTS:
        _open_running_app()
        return

    _open_log()
    import tkinter
    from tkinter import filedialog, messagebox

    window = tkinter.Tk()
    window.title(TITLE)
    window.resizable(False, False)
    window.iconbitmap(os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'images', 'app.ico'))
    try:
        port = prepare()
    except Exception as error:
        print(f'Start failed: {error!r}')
        messagebox.showerror(TITLE, f'The app could not start.\n\n{error}')
        return
    address = f'http://localhost:{port}'
    with open(_address_file(), 'w') as f:
        f.write(address)
    threading.Thread(target=run_server, daemon=True).start()

    def close():
        if messagebox.askokcancel(TITLE, 'Close the app? Billing stops until you open it again.'):
            window.destroy()

    def bring_old_data():
        messagebox.showinfo(TITLE, 'Close the old app first. Then choose its "data" folder.')
        folder = filedialog.askdirectory(title='Choose the "data" folder of the old app')
        if not folder:
            return
        try:
            backup.import_folder(folder)
        except BusinessError as error:
            messagebox.showerror(TITLE, str(error))
            return
        old_data.destroy()
        messagebox.showinfo(TITLE, 'The old data is here now. Log in with your old password.')
        webbrowser.open(address)

    def button(text, command, **style):
        widget = tkinter.Button(window, text=text, command=command, font=('Segoe UI', 11), relief='flat',
                                cursor='hand2', width=28, pady=6, **style)
        widget.pack(padx=30, pady=5)
        return widget

    tkinter.Label(window, text='The app is running', font=('Segoe UI', 15, 'bold'), fg='#2d8c74').pack(pady=(20, 2))
    tkinter.Label(window, text='Keep this window open while you work.', font=('Segoe UI', 10)).pack(pady=(0, 12))
    button('Open', lambda: webbrowser.open(address), bg='#3bb89e', fg='white')
    if backup.is_empty():
        old_data = button('Bring data from the old app', bring_old_data)
    button('Close the app', close)
    tkinter.Label(window, text=f'Version {VERSION}   {address}', font=('Segoe UI', 9), fg='#777').pack(pady=(8, 14))
    window.protocol('WM_DELETE_WINDOW', close)

    if '--updated' in sys.argv:
        window.iconify()  # the page that started the update opens itself again
    else:
        webbrowser.open(address)
    window.mainloop()
