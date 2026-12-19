# docs/assets/demo.tape — Record with: vhs docs/assets/demo.tape
Output docs/assets/demo.gif

Set Shell "bash"
Set FontSize 16
Set Width 1040
Set Height 560
Set Padding 20
Set Theme "Catppuccin Mocha"
Set TypingSpeed 35ms

Hide
Type 'export WARPBEAM_HOME="$(mktemp -d)" D="$(mktemp -d)"'
Enter
Type 'export PS1="\[\e[1;36m\]warpbeam\[\e[0m\] $ "'
Enter
Type 'clear'
Enter
Show

# Beat 1: Initialize from wheel and anchor EF-204 rev 1 (42 MPa)
Type '# 1. Anchor revision 1 from wheel (offline, 0 runtime deps)'
Enter
Sleep 400ms
Type 'warpbeam demo --export "$D" >/dev/null && warpbeam demo >/dev/null'
Enter
Sleep 500ms
Type 'ref=$(warpbeam search "EF-204" | python -c "import json,sys; print(json.load(sys.stdin)[\"results\"][0][\"ref\"])")'
Enter
Type 'warpbeam --pretty resolve "$ref"'
Enter
Sleep 2s

# Beat 2: Replace with rev 2 (46 MPa) -> old ref fails closed with 409 stale
Type '# 2. Replace EF-204 (42 -> 46 MPa); old ref refuses to drift or leak'
Enter
Sleep 400ms
Type 'warpbeam ingest "$D/2-upsert.json" && warpbeam --pretty resolve "$ref" ; echo "exit=$?"'
Enter
Sleep 2.8s

# Beat 3: Withdraw EF-204; unrelated Chinese report EF-2040 stays readable
Type '# 3. Withdraw EF-204; EF-2040 (Chinese) remains searchable'
Enter
Sleep 400ms
Type 'warpbeam source apply "$D/3-withdraw.json" >/dev/null && warpbeam search "EF-204" && warpbeam --pretty search "混凝土"'
Enter
Sleep 2.8s

# Beat 4: Show honest Chinese ranking regression hidden by Recall@10 = 1.0
Type '# 4. Why lexical stays default (Recall@10 = 1.0 hides rank 1 -> 2 drop)'
Enter
Sleep 400ms
Type 'warpbeam demo --walkthrough | python -c "import json,sys; print(json.dumps(json.load(sys.stdin)[\"ranking\"][\"regression_example\"], indent=2, ensure_ascii=False))"'
Enter
Sleep 3.5s
