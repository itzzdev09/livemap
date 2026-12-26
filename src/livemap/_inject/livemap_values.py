"""Describes a value in a few words. Standard library only.

This runs in the middle of the project's own calls, so it must never run the
project's code: no `repr()`, no properties, no `len()` on a class of theirs. A
`__repr__` can query a database, or fail on an object that isn't finished yet.
"""

import re
import types
from collections import deque
from itertools import islice

_LONGEST = 110
_TEXT = 48
_ITEMS = 3
_PLAIN = (bool, float, complex, type(None), type(Ellipsis), type(NotImplemented), range, slice)
_NAMED = (types.FunctionType, types.BuiltinFunctionType, types.MethodType)
_PRIVATE = re.compile(r"passw|secret|api_?key|credential|(access|auth)_?token|private_?key", re.I)
_field_names: dict = {}  # class -> the names in its __slots__


def describe(value, name=""):
    """`name` is the parameter or field it was in, for keeping secrets out."""
    try:
        text = _hidden(name, value) or _show(value, 2)
    except Exception:
        return type(value).__name__  # it changed in another thread, or is stranger than expected
    return text if len(text) <= _LONGEST else text[: _LONGEST - 1] + "…"


def _hidden(name, value):
    kind = type(value)
    if (kind is str or kind is bytes) and value and _PRIVATE.search(name):
        return "(hidden)"
    return None


def _show(value, depth):
    # Always `type(value)`, because a proxy object can run code to answer `isinstance`.
    kind = type(value)
    if kind is str:
        return _quoted(value)
    if kind is int:
        return repr(value) if value.bit_length() < 200 else f"int of {value.bit_length()} bits"
    if kind in _PLAIN:
        return repr(value)
    name = kind.__name__
    if issubclass(kind, type):
        return f"class {type.__dict__['__name__'].__get__(value)}"
    if kind in _NAMED:
        return f"{value.__name__}()"
    if kind is types.ModuleType:
        return f"module {value.__name__}"
    if "_member_map_" in kind.__dict__:  # an Enum
        return f"{name}.{object.__getattribute__(value, '_name_')}"
    if issubclass(kind, BaseException):
        given = BaseException.__dict__["args"].__get__(value)
        return f"{name}({_quoted(given[0])})" if given and type(given[0]) is str else name
    if issubclass(kind, bytes | bytearray):
        base = bytes if issubclass(kind, bytes) else bytearray
        return _quoted(bytes(base.__getitem__(value, slice(_TEXT + 1))))
    if issubclass(kind, str):
        return f"{name}({_quoted(str.__getitem__(value, slice(None)))})"
    if issubclass(kind, int):
        return f"{name}({int.__repr__(value)})"
    if issubclass(kind, float):
        return f"{name}({float.__repr__(value)})"
    if issubclass(kind, tuple):
        fields = kind.__dict__.get("_fields")
        if type(fields) is tuple:  # a named tuple
            return _with_fields(name, zip(fields, tuple.__iter__(value), strict=False), depth)
        ends = ("(", ",)" if tuple.__len__(value) == 1 else ")")
        return _several(tuple.__iter__(value), tuple.__len__(value), ends, depth, kind, tuple)
    if issubclass(kind, list):
        return _several(list.__iter__(value), list.__len__(value), "[]", depth, kind, list)
    if issubclass(kind, deque):
        return _several(deque.__iter__(value), deque.__len__(value), "[]", depth, kind, None)
    if issubclass(kind, dict):
        return _dict(value, depth, kind)
    if issubclass(kind, set | frozenset):
        base = set if issubclass(kind, set) else frozenset
        size = base.__len__(value)
        if not size or size > 20 or not depth:
            return f"{name}()" if not size else f"{{{size} items}}"
        # Sorted, because the order of a set differs from one run to the next.
        texts = sorted(_show(item, depth - 1) for item in base.__iter__(value))
        more = f", … {size} in total" if size > _ITEMS else ""
        return "{" + ", ".join(texts[:_ITEMS]) + more + "}"
    shape = kind.__dict__.get("shape")
    if type(shape) is types.GetSetDescriptorType:  # an array
        return f"{name}(shape={shape.__get__(value)})"
    return _with_fields(name, _fields(value, kind), depth)


def _quoted(value):
    if len(value) <= _TEXT:
        return repr(value)
    return repr(value[:_TEXT]) + "…"


def _several(items, size, ends, depth, kind, plain):
    title = "" if kind is plain else kind.__name__
    if not size:
        return title + ends[0] + ends[1].replace(",", "")
    if not depth:
        return f"{title}{ends[0]}{size} item{'' if size == 1 else 's'}{ends[1].replace(',', '')}"
    text = ", ".join(_show(item, depth - 1) for item in islice(items, _ITEMS))
    if size > _ITEMS:
        text += f", … {size} in total"
    return title + ends[0] + text + ends[1]


def _dict(value, depth, kind):
    title = "" if kind is dict else kind.__name__
    size = dict.__len__(value)
    if not size:
        return title + "{}"
    if not depth:
        return f"{title}{{{size} key{'' if size == 1 else 's'}}}"
    parts = []
    for key, item in islice(dict.items(value), _ITEMS):
        shown = (type(key) is str and _hidden(key, item)) or _show(item, depth - 1)
        parts.append(f"{_show(key, 0)}: {shown}")
    if size > _ITEMS:
        parts.append(f"… {size} in total")
    return title + "{" + ", ".join(parts) + "}"


def _fields(value, kind):
    """An object's own attributes, read without running anything of its class's."""
    if kind.__dictoffset__:
        try:
            own = object.__getattribute__(value, "__dict__")
        except AttributeError:
            own = None
        if type(own) is dict:
            yield from islice(dict.items(own), 40)
    names = _field_names.get(kind)
    if names is None:
        names = _field_names[kind] = [
            (name, slot)
            for base in type.__dict__["__mro__"].__get__(kind)
            for name, slot in type.__dict__["__dict__"].__get__(base).items()
            if type(slot) is types.MemberDescriptorType and not name.startswith("__")
        ]
    for name, slot in names[:40]:
        try:
            yield name, slot.__get__(value)
        except AttributeError:
            pass  # not set yet


def _with_fields(name, fields, depth):
    if not depth:
        return name
    parts = []
    for field, item in fields:
        # An empty field says little, and there's only room for a few.
        if item is None or item is False or (type(item) in (str, list, dict, tuple) and not item):
            continue
        if len(parts) == _ITEMS:
            parts.append("…")
            break
        field = str(field)
        parts.append(f"{field.lstrip('_')}={_hidden(field, item) or _show(item, depth - 1)}")
    return f"{name}({', '.join(parts)})" if parts else name
