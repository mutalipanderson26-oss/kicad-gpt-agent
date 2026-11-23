import os


def refresh_user_setting(name):
    """Pick up a newly saved Windows user variable in an existing terminal."""
    if os.name != "nt" or os.environ.get(name):
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
        if isinstance(value, str) and value.strip():
            os.environ[name] = value.strip()
    except FileNotFoundError:
        pass
