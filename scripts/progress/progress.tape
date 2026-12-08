Output progress.gif
Set Shell bash
Set FontSize 16
Set Width 1200
Set Height 640
Set Padding 16
Set TypingSpeed 30ms
Set Framerate 12

Hide
Type `PORT=$(jq -r .port /tmp/mlc-verify/current/run.json); AUTH="Authorization: Bearer $(cat /tmp/mlc-verify/current/token)"; export PS1='$ '`
Enter
Type `show() { curl -s -H "$AUTH" 127.0.0.1:$PORT/state | jq -c '{bot: .snapshot.bot.state, live_mode: .snapshot.bot.live_mode, activity: .snapshot.activity.kind, mana: .snapshot.vitals.mana_pct, x: .snapshot.position.x}'; }`
Enter
Type "clear"
Enter
Show

Type `echo "fake bot hunting on 127.0.0.1:$PORT, live_mode must stay false"`
Enter
Sleep 1s
Type `for i in 1 2 3 4 5 6 7 8 9 10; do show; sleep 1.5; done; echo hunt-$((1+1))`
Enter
Wait+Screen@40s /hunt-2/
Sleep 1s

Type "clear"
Enter
Type "verify/scripts/mlc-verify cmd estop progress-estop | head -n 6"
Enter
Sleep 2s
Type "show"
Enter
Sleep 2s

Type "verify/scripts/mlc-verify serial progress-fw P 'D shift+w' X | head -n 3"
Enter
Sleep 4s
Type `echo "X released all inputs (firmware replied OK)"`
Enter
Sleep 4s
