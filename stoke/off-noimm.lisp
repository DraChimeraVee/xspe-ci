(setf (fdefinition 'port-imm-improve) (lambda (e k w c p &rest a) (declare (ignore e k w a)) (values c p)))
