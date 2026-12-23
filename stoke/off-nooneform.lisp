(setf (fdefinition 'writes-one-form) (lambda (cost costs writes) (declare (ignore costs)) (values cost writes)))
