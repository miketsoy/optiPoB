-- Headless guard check: the optimizer bridge must never start in headless workers.
dofile("_pob_headless/HeadlessWrapper.lua")
assert(_G.__callbackTable__ ~= nil, "expected HeadlessWrapper callback table")
newBuild()
assert(build.optimizerBridge == nil, "OptimizerBridge started in headless mode!")
print("HEADLESS BRIDGE CHECK OK: optimizerBridge is nil")
