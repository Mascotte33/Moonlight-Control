running=$(pgrep -af 'claude -p.*--agent builder' | grep -o 'issue #[0-9]*' | grep -o '[0-9]*' | sort -u | tr '\n' ' ')
echo "RUNNING $running"
filter='{message: {content: [(.message.content | arrays)[]? | {type: .type, name: (.name // null), text: ((.text | strings | .[0:300]) // null), input: ((.input | objects | {description: ((.description | strings | .[0:300]) // null), command: ((.command | strings | .[0:300]) // null), file_path: ((.file_path | strings | .[0:300]) // null)}) // null)}]}}'
for log in ~/mlc-builder-[0-9]*.log; do
    [ -f "$log" ] || continue
    issue=${log##*mlc-builder-}
    issue=${issue%.log}
    mtime=$(stat -c %Y "$log")
    echo "MTIME $issue $mtime"
    awk -v issue="$issue" -v mtime="$mtime" -v filter="$filter" '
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
            if (last != "") {
                printf "LAST %s ", issue
                fflush()
                cmd = "jq -c \047" filter "\047 2>/dev/null || echo {}"
                print last | cmd
                close(cmd)
            }
            else print "TEXT " issue " " substr(text, 1, 300)
        }' "$log"
done
