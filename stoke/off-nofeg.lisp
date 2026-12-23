(setf (fdefinition 'port-feg-candidates) (lambda (&rest a) (declare (ignore a)) nil))
(setf (fdefinition 'fuse-simplify-demanded) (lambda (e &rest a) (declare (ignore a)) e))
