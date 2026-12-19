import ctypes, os, sys, time
pob = r'C:\Users\miketsoy\AppData\Roaming\Path of Building Community (PoE2)'
os.chdir(pob)
os.add_dll_directory(pob)
lua = ctypes.CDLL(os.path.join(pob,'lua51.dll'))
lua.luaL_newstate.restype = ctypes.c_void_p
lua.luaL_openlibs.argtypes=[ctypes.c_void_p]
lua.luaL_loadfile.argtypes=[ctypes.c_void_p, ctypes.c_char_p]
lua.lua_pcall.argtypes=[ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
lua.lua_tolstring.argtypes=[ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]
lua.lua_tolstring.restype=ctypes.c_char_p
lua.luaL_loadstring.argtypes=[ctypes.c_void_p, ctypes.c_char_p]
L=lua.luaL_newstate(); lua.luaL_openlibs(L)
def runstr(s):
    rc=lua.luaL_loadstring(L, s.encode('utf-8'))
    if rc==0: rc=lua.lua_pcall(L,0,0,0)
    if rc!=0:
        sz=ctypes.c_size_t(); print('LUAERR', lua.lua_tolstring(L,-1,ctypes.byref(sz)).decode('utf-8','replace')); sys.exit(1)
runstr('package.path = "./?.lua;./lua/?.lua;./lua/?/init.lua;" .. package.path; arg = {[0]="HeadlessWrapper.lua"}')
def runfile(path):
    rc=lua.luaL_loadfile(L, path.encode('utf-8'))
    if rc == 0: rc=lua.lua_pcall(L,0,0,0)
    if rc != 0:
        sz=ctypes.c_size_t(); print('LUAERR', rc, lua.lua_tolstring(L,-1,ctypes.byref(sz)).decode('utf-8','replace')); sys.exit(1)
t=time.time(); runfile(sys.argv[1]); print('wrapper elapsed', round(time.time()-t,2))
path = sys.argv[2]
runstr('SCRIPT_ARGS = {' + ','.join(repr(x) for x in sys.argv[3:]) + '}')
runstr('SCRIPT_PATH = ' + repr(path))
t=time.time(); runfile(path); print('script', os.path.basename(path), 'elapsed', round(time.time()-t,2))