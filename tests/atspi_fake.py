"""A fake accessibility registry and applications on a private D-Bus, for check_atspi_failures.py.

Usage: atspi_fake.py <scene>. The scene is a list of nodes in JSON. A node's `fail` maps a read to how it
fails: `mute` (no answer), `error`, `type` (a wrong type), `path` (an object path, for text), `null` (child only: an answered null reference), or `once-` and one of those for the first read
only. A line on stdin is a command in JSON, `{"fail": [name, read, how]}` or `{"emit": [name, number]}` (a
focus event from that node). Closing stdin prints every read that arrived.
"""
import json
import os
import sys

from gi.repository import Gio, GLib

ROOT = '/org/a11y/atspi/accessible/root'
ACC = 'org.a11y.atspi.Accessible'
ROLES = {'desktop frame': 14, 'application': 75, 'frame': 23, 'password text': 40, 'button': 43, 'panel': 39}
XML = f'''<node><interface name="{ACC}">
<method name="GetChildAtIndex"><arg type="i" direction="in"/><arg type="(so)" direction="out"/></method>
<method name="GetIndexInParent"><arg type="i" direction="out"/></method>
<method name="GetRole"><arg type="u" direction="out"/></method>
<method name="GetState"><arg type="au" direction="out"/></method>
<method name="GetApplication"><arg type="(so)" direction="out"/></method>
<method name="GetInterfaces"><arg type="as" direction="out"/></method>
<method name="GetRelationSet"><arg type="a(ua(so))" direction="out"/></method>
</interface><interface name="org.a11y.atspi.Text">
<method name="GetText"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="s" direction="out"/></method>
</interface><interface name="org.freedesktop.DBus.Properties">
<method name="Get"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
</interface></node>'''
REGISTRY = '''<node><interface name="org.a11y.atspi.Registry">
<method name="RegisterEvent"><arg type="s" direction="in"/><arg type="as" direction="in"/><arg type="s" direction="in"/></method>
<method name="DeregisterEvent"><arg type="s" direction="in"/></method>
</interface></node>'''
SHOWING = 1 << 25


class Tree:
    def __init__(self, scene):
        self.nodes, self.failed, self.calls = {}, set(), []
        self.add(ROOT, {'role': 'desktop frame', 'children': scene}, '/')

    def add(self, path, node, parent):
        self.nodes[path] = {**node, 'parent': parent, 'paths': []}
        for i, child in enumerate(node.get('children', [])):
            where = f'/n{len(self.nodes)}'
            self.nodes[path]['paths'].append(where)
            self.add(where, child, path)

    def how(self, path, kind):
        how = self.nodes[path].get('fail', {}).get(kind)
        if how and how.startswith('once-'):
            if (path, kind) in self.failed:
                return None
            self.failed.add((path, kind))
            return how[5:]
        return how

    def answer(self, bus, _sender, path, _iface, method, args, call):
        node, args = self.nodes[path], args.unpack()
        kind = {'GetRole': 'role', 'GetState': 'state', 'GetChildAtIndex': 'child', 'GetText': 'text'}.get(method)
        if method == 'Get':
            kind = {'Name': 'name', 'ChildCount': 'count', 'Parent': 'parent', 'Description': 'description',
                    'ToolkitName': 'toolkit', 'Version': 'version'}.get(args[1])
        self.calls.append((node.get('name', ''), kind or method))
        how = self.how(path, kind)
        if how == 'mute':
            return
        if how == 'error':
            return call.return_dbus_error('org.freedesktop.DBus.Error.Failed', 'the application is broken')
        me = bus.get_unique_name()
        if how == 'null':
            return call.return_value(GLib.Variant('((so))', ((me, '/org/a11y/atspi/null'),)))
        if method == 'Get':
            value = {'name': lambda: GLib.Variant('s', node.get('name', '')),
                     'description': lambda: GLib.Variant('s', ''),
                     'toolkit': lambda: GLib.Variant('s', node.get('toolkit', ['gtk'])[0]),
                     'version': lambda: GLib.Variant('s', node.get('toolkit', ['', '3.24.52'])[1]),
                     'count': lambda: GLib.Variant('i', len(node['paths'])),
                     'parent': lambda: GLib.Variant('(so)', (me, node['parent']))}.get(
                         kind, lambda: GLib.Variant('i', len(node.get('text', ''))))()
            if how in ('type', 'path'):
                value = GLib.Variant('d', 1.0) if how == 'type' else GLib.Variant('o', '/a/path')
            return call.return_value(GLib.Variant('(v)', (value,)))
        app = path
        while self.nodes[app]['parent'] not in (ROOT, '/'):
            app = self.nodes[app]['parent']
        reply = {'GetApplication': lambda: ('((so))', ((me, app),)),
                 'GetRole': lambda: ('(u)', (ROLES[node['role']],)),
                 'GetState': lambda: ('(au)', ([SHOWING, 0],)),
                 'GetChildAtIndex': lambda: ('((so))', ((me, node['paths'][args[0]]),)),
                 'GetIndexInParent': lambda: ('(i)', (0,)),
                 'GetInterfaces': lambda: ('(as)', ([ACC] + (['org.a11y.atspi.Text'] if 'text' in node else []),)),
                 'GetRelationSet': lambda: ('(a(ua(so)))', ([],)),
                 'GetText': lambda: ('(s)', (node.get('text', ''),))}[method]
        call.return_value(GLib.Variant(*reply()))


def main():
    assert os.environ.get('AI_MIRROR_PRIVATE_BUS') == os.environ['DBUS_SESSION_BUS_ADDRESS'], 'not a private bus'
    tree = Tree(json.loads(sys.argv[1]))
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    for path in tree.nodes:
        for iface in Gio.DBusNodeInfo.new_for_xml(XML).interfaces:
            bus.register_object(path, iface, tree.answer, None, None)
    bus.register_object('/org/a11y/atspi/registry', Gio.DBusNodeInfo.new_for_xml(REGISTRY).interfaces[0],
                        lambda *a: a[-1].return_value(None), None, None)
    loop = GLib.MainLoop()

    def command(*_):
        line = sys.stdin.readline()
        if not line:
            print(json.dumps(tree.calls), flush=True)
            loop.quit()
            return False
        (what, (name, *args)), = json.loads(line).items()
        path = next(p for p, node in tree.nodes.items() if node.get('name') == name)
        if what == 'fail':
            tree.nodes[path]['fail'] = {args[0]: args[1]}
        else:
            bus.emit_signal(None, path, 'org.a11y.atspi.Event.Object', 'StateChanged', GLib.Variant(
                '(siiva{sv})', ('focused', args[0], 0, GLib.Variant('i', 0), {})))
        print('done', flush=True)
        return True
    GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_LOW, GLib.IO_IN | GLib.IO_HUP, command)
    Gio.bus_own_name_on_connection(bus, 'org.a11y.atspi.Registry', 0, lambda *_: print('ready', flush=True), None)
    loop.run()


if __name__ == '__main__':
    main()
