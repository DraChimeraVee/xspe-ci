;; today's engine asked more: for every covered write, ten times the steps
(setf (fdefinition 'port-stoke-threshold) (lambda (kind) (declare (ignore kind)) 0))
(setq *isel-stoke-steps* 20000)
