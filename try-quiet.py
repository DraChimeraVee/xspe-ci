# a pipeline that is not in the library yet is no fault: the debug layer's message 971 is ignored, for a try
p = 'tools/ctil/resolute/dx12/dx12.c'
s = open(p).read()
a = '\t\t\tD3D12_MESSAGE_ID_CLEARDEPTHSTENCILVIEW_MISMATCHINGCLEARVALUE\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, a[:-1] + ',\n\t\t\tD3D12_MESSAGE_ID_LOADPIPELINE_NAMENOTFOUND\n'))
