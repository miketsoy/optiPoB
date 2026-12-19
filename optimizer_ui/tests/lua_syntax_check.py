"""Syntax-check Lua files with the lua51.dll bundled with PoB (no Lua interpreter needed)."""
import ctypes, sys
from pathlib import Path

def check(path):
    lua = ctypes.WinDLL(str(Path(__file__).resolve().parents[2] / "lua51.dll"))
    lua.luaL_newstate.restype = ctypes.c_void_p
    lua.luaL_loadbuffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
    lua.luaL_loadbuffer.restype = ctypes.c_int
    lua.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]
    lua.lua_tolstring.restype = ctypes.c_char_p
    lua.lua_close.argtypes = [ctypes.c_void_p]
    state = lua.luaL_newstate()
    data = path.read_bytes()
    rc = lua.luaL_loadbuffer(state, data, len(data), str(path).encode())
    if rc != 0:
        size = ctypes.c_size_t()
        msg = lua.lua_tolstring(state, -1, ctypes.byref(size))
        print("SYNTAX ERROR", path, msg.decode("utf-8", "replace"))
    else:
        print("OK", path)
    lua.lua_close(state)
    return rc == 0

if __name__ == "__main__":
    from pathlib import Path
    ok = all([check(Path(p)) for p in sys.argv[1:]])
    raise SystemExit(0 if ok else 1)

