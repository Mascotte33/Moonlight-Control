running=$(pgrep -af 'claude -p.*--agent builder' | grep -o 'issue #[0-9]*' | grep -o '[0-9]*' | sort -u | tr '\n' ' ')
echo "RUNNING $running"
for log in ~/mlc-builder-[0-9]*.log; do
    [ -f "$log" ] || continue
    issue=${log##*mlc-builder-}
    issue=${issue%.log}
    mtime=$(stat -c %Y "$log")
    echo "MTIME $issue $mtime"
    awk -v issue="$issue" -v mtime="$mtime" '
        /^START [0-9]+/ { started = $2; turns = 0; next }
        /^\{"type":"assistant"/ { turns++; last = $0; next }
        /^\{"type":"result"/ {
            line = $0
            sub(/^\{/, "{\"logged_at\":" (started ? started : mtime) ",", line)
            print "RESULT " issue " " line
            turns = 0
            next
        }
        /[^ \t\r]/ { text = $0 }
        END {
            print "TURNS " issue " " turns + 0
            if (last != "") print "LAST " issue " " substr(last, 1, 400)
            else print "TEXT " issue " " substr(text, 1, 300)
        }' "$log"
done
