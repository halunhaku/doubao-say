"""Query KWin's active window over the session bus."""
import json
import os
import tempfile
from uuid import UUID, uuid4

from gi.repository import Gio, GLib

_SCRIPTING = "org.kde.kwin.Scripting"
_REPLY = Gio.DBusNodeInfo.new_for_xml("""
<node><interface name="md.lifeos.DoubaoSay.KWin">
  <method name="Window">
    <arg type="s" direction="in"/>
    <arg type="s" direction="in"/>
    <arg type="i" direction="in"/>
  </method>
</interface></node>
""").interfaces[0]
_TIMEOUT_MS = 300


def _call(bus, service, path, interface, method, arguments=None):
    return bus.call_sync(service, path, interface, method, arguments, None,
                         Gio.DBusCallFlags.NO_AUTO_START, _TIMEOUT_MS, None)


def _query_window(bus, owner, folder):
    # Gio dispatches the reply in the context of the calling thread. Use a
    # private context so a query from GTK cannot dispatch unrelated UI events.
    context = GLib.MainContext.new()
    loop = GLib.MainLoop.new(context, False)
    path = "/md/lifeos/DoubaoSay/KWin/" + uuid4().hex
    reply = None

    def receive(_bus, sender, _path, _interface, _method, args, invocation):
        nonlocal reply
        if sender == owner:
            reply = args.unpack()
            loop.quit()
        invocation.return_value(None)

    source = GLib.timeout_source_new(_TIMEOUT_MS)
    source.set_callback(lambda *_: loop.quit() or GLib.SOURCE_REMOVE)
    context.push_thread_default()
    registration = None
    script_file = os.path.join(folder, "focus.js")
    try:
        registration = bus.register_object(path, _REPLY, receive, None, None)
        with open(script_file, "w", encoding="utf-8") as script:
            script.write(f"""
                var w = workspace.activeWindow || workspace.activeClient;
                callDBus({json.dumps(bus.get_unique_name())}, {json.dumps(path)},
                         "{_REPLY.name}", "Window",
                         w ? String(w.internalId) : "",
                         w ? String(w.resourceClass) : "",
                         w ? Number(w.pid) : 0);
            """)
        try:
            script_id, = _call(bus, owner, "/Scripting", _SCRIPTING, "loadScript",
                               GLib.Variant("(ss)", (script_file, path))).unpack()
            if script_id < 0:
                return None
            try:
                _call(bus, owner, f"/Scripting/Script{script_id}", "org.kde.kwin.Script", "run")
            except GLib.Error as error:
                if not any(error.matches(Gio.dbus_error_quark(), code) for code in (
                        Gio.DBusError.UNKNOWN_OBJECT, Gio.DBusError.UNKNOWN_METHOD)):
                    raise
                # Older KWin versions exported the script at /<id>.
                _call(bus, owner, f"/{script_id}", "org.kde.kwin.Script", "run")
            source.attach(context)
            loop.run()
            return reply
        finally:
            try:
                _call(bus, owner, "/Scripting", _SCRIPTING, "unloadScript",
                      GLib.Variant("(s)", (path,)))
            except GLib.Error:
                pass
    finally:
        source.destroy()
        if registration:
            bus.unregister_object(registration)
        context.pop_thread_default()


def kwin_window():
    """Return a compositor window UUID and app class, or fail closed."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        owner, = _call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                       "org.freedesktop.DBus", "GetNameOwner",
                       GLib.Variant("(s)", ("org.kde.KWin",))).unpack()
        with tempfile.TemporaryDirectory(prefix="doubao-kwin-") as folder:
            reply = _query_window(bus, owner, folder)
        if reply:
            window, app_class, pid = reply
            identity = UUID(window)
            app_class = app_class.casefold()
            if (identity.int and app_class and app_class != "md.lifeos.doubaosay"
                    and pid != os.getpid()):
                return f"kwin:{owner}:{identity}", app_class
    except (GLib.Error, OSError, ValueError):
        pass
    return None
