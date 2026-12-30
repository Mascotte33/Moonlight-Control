f=~/.config/mlc/builder-fallback-token; if grep -q '[A-Za-z0-9]' $f 2>/dev/null; then echo token $(stat -c %Y $f); fi; true
