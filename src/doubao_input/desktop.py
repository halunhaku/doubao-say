"""Desktop session detection, usable before GTK or runtime dependencies load."""
import os


def is_wayland():
    return bool(os.environ.get("WAYLAND_DISPLAY")
                or os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
                or os.environ.get("XDG_SESSION_TYPE") == "wayland")


def is_x11():
    # DISPLAY can refer to XWayland. Never use it to bypass Wayland focus guards.
    return bool(os.environ.get("DISPLAY") and not is_wayland())


def target_backend():
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    if is_wayland():
        desktops = {name.casefold() for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP")
                    for name in os.environ.get(key, "").split(":")}
        if desktops & {"kde", "plasma"} or os.environ.get("KDE_FULL_SESSION") == "true":
            return "kde-wayland"
    return "x11" if is_x11() else "unavailable"
