# the one name of the state that both use, for a try: gpupresent.lisp's second name becomes the place itself
p = 'src/sys/nx/gpupresent.lisp'
s = open(p).read()
for a, b in ((' (type gfx *mx-dx12-gfx*))', ')'), ('(defvar *mx-dx12-gfx* (present:dgx-gfx present:*dx12gfx*))\n', ''),
             ('(let ((pg *mx-dx12-gfx*))', '(let ((pg (present:dgx-gfx present:*dx12gfx*)))')):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(p, 'w').write(s)
