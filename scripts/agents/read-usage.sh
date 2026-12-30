awk 'FNR == 1 { f = 0 } /^START / { f = ($3 == "fallback") } !f && /"type":"rate_limit_event"/ { l = $0 } END { if (l) print l }' ~/mlc-*.log 2>/dev/null; true
