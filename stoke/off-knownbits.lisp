;; the known-bits simplifier (fuse.lisp), which no search calls, after the demanded bits
(let ((o (fdefinition 'fuse-simplify-demanded)))
  (setf (fdefinition 'fuse-simplify-demanded)
        (lambda (e &optional (w 64)) (let ((d (funcall o e w))) (or (fuse-simplify-known-bits d) d)))))
