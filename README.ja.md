# orca-duet MCP(日本語)

[English](README.md)(英語版が正本です。食い違う時は英語版に従ってください)

claude.ai の Claude(Duet や、カスタムコネクタを足した会話)から、**自分の PC の Orca の BOT の判断待ちを読み、1つの BOT に問いを送る**ための小さな MCP サーバーです。PC から離れている時に使います。

claude.ai には**カスタムコネクタ**として足します。claude.ai は Anthropic のクラウドから呼んでくるので、PC にインターネットから届く道が要ります。この説明では Tailscale Funnel を使います。

> 状態: 版 0.1.1(出たばかりの版)。何を確かめ、何を確かめていないかは「確かめた範囲」の節に、0.1.0 から変わった所は [CHANGELOG.md](CHANGELOG.md)(英語)にあります。
> Tailscale の手順は公式の説明から書きました。claude.ai の画面の名前は、アプリと画面の言語で違います(「claude.ai にコネクタを足す」の節)。

## できること(道具は5つ)

| 道具 | すること | claude.ai の許可の推奨 |
|---|---|---|
| `list_needs_you` | 設定した BOT の、判断待ちと待ちの項目を一覧で読む(BOT ごとに先頭の50件まで) | 常に許可 |
| `show_item` | 判断待ちか待ちの項目1件の中身と出来事の一部を読む(BOT の名前と番号を渡す)。ほかの状態の項目は断る。読む量は「読む量の限り」の節 | 常に許可 |
| `ask_orchestrator` | 送り先に決めた BOT(設定の `orchestrator`)に問いを1件送る。本文の頭に1行(`body_prefix`)が付き、どこから来たかが分かる。題は100文字、本文は2000文字まで | **毎回確認** |
| `wait_reply` | 送った問いへの返事を待つ。1回で最長45秒、5秒おきに受信箱を読む。1つの問いに8回(約6分)まで。読むだけ | 常に許可 |
| `read_replies` | 前に送った問いへの返事を、問いごとにまとめて読む。待たない。読むだけ | 常に許可 |

**できないこと**: 項目の書き換え・状態の変更・自動実行・BOT の作成・端末の作成・送り先に決めた BOT 以外への送信。打てる orca の命令は決まった4つの形(項目の一覧・項目1件・問いの送信・受信箱を読む)だけで、それ以外は orca を起動する前に断ります(`server.py` の `check_allowed`)。受信箱は既読にしない読み方(`orca orchestration inbox`)で読み、このサーバーが送った問いに結びつく手紙だけを返します。

### `ask_orchestrator` が返す結果

orca に問いを渡した後の結果は、`status` の3つの値のどれかになります。Claude がすることは結果の `nextSteps` に書いて返します。

| `status` | `sent` | 意味 | Claude に伝えること |
|---|---|---|---|
| `accepted` | `true` | Orca が問いを受け付け、サーバーが問いの id を控えた | 使う人に知らせ、`wait_reply` で返事を待つ |
| `accepted_untracked` | `true` | Orca は受け付けたが、返事を claude.ai から追えない(orca が問いの id を返さなかった、または控えに書けなかった)。返事は PC の Orca には届く | 使う人に知らせる。送り直さない。待たない |
| `unknown` | `null` | orca が時間内に答えなかった、答えを読めなかった、または答えに成否がはっきり書かれていなかった(`"ok": true` でも `"ok": false` でもない)。問いが届いたかどうかは分からない | Orca を見てもらうよう使う人に伝える。頼まれない限り送り直さない |

orca を起動する前に止まった呼び出し(入力の誤り・送る数の上限・Orca の端末の外で起動した)は `Refused: ...` を返し、何も送っていません。orca 自身が `"ok": false` と答えた時は `Failed: ...` で、この時も送っていません。`unknown` の送信は、届いているかもしれないので `send_limit_per_hour` の数に入れます。1時間の上限の枠は orca を起動する前に取り、確かに失敗した時だけ戻します。同時に2件送っても、最後の1枠を両方が使うことはありません。

**結果を自分のプログラムで読む時は、`sent` より先に `status` を見てください。** 0.1.0 の結果では `sent` はいつも `true` でしたが、今は成否が分からない時に `null` になります。「`true` 以外は失敗なので送り直す」という作りだと、同じ問いを2回送ってしまいます。JSON でない結果は `Refused:` か `Failed:` で始まり、その時は何も送っていません。

```python
result = json.loads(text)             # text: ask_orchestrator が返した文(Refused/Failed 以外は JSON)
if result["status"] == "accepted":
    wait_for(result["questionId"])    # wait_reply が役に立つのはこの時だけ
elif result["status"] == "accepted_untracked":
    tell_user("送りました。返事は Orca に届きます。ここからは追えません。")
else:                                 # "unknown": sent は null。自分の判断で送り直さない
    tell_user("届いたかを確かめられませんでした。Orca を見てください。")
```

`wait_reply` と `read_replies` は、「返事はまだ」と「受信箱を読めなかった」を分けて返します。読めなかった時、`wait_reply` は待たずにすぐ `"status": "check failed"` を返し、`read_replies` はその問いに `could not check: ...` と出します。どちらも「返事が無い」という意味ではありません。

### Claude が読める項目

読めるのは、設定した BOT の、**判断待ち**と**待ち**の項目だけです(`list_needs_you` が Orca に頼む2つの状態)。`show_item` は、呼ばれるたびに項目の状態を Orca から読み直します。完了・進行中・予定などほかの状態の項目は、前の一覧で番号を知っていても断ります。状態を読み取れない項目も見せません。

Orca の答えがこの版の知らない形だった時(Orca の更新の後などに、一覧が無い・欄が無い・型が違う)は、`orca's answer did not have the expected form (no list of items)` のようなエラーを返します。そういう答えを「判断待ちは無い」に言い換えることはありません。本当に空の一覧は、今までどおり正常な答えです。`list_needs_you` では、その BOT の所にエラーが出て、ほかの BOT の一覧は返ります。ある BOT の一覧に、ほかの BOT の項目や、持ち主の名前が無い項目が混ざっていた時も同じエラーにし、その一覧は1件も渡しません。文のはずの欄(題・説明・出来事の文・返事の本文)が別の型で届いた時もエラーにし、その中身は渡しません。

### 読む量の限り

サーバーは、BOT ごとに1回、項目ごとに1回だけ orca に尋ね、orca が返した1ページを読みます。

- `list_needs_you` が返すのは、BOT ごとに**先頭の50件まで**です。それより多い BOT の残りは Orca でしか見えません。結果には「まだある」という印は付きません。
- `show_item` の `recentEvents` は、その項目の**最初の50件の出来事のうち、最後の12件**です(古い順)。出来事が50件を超える項目では、これは最新の出来事ではありません(39〜50件目で、一番新しい物ではない)。Claude には道具の説明でそう伝えています。そういう項目の最新の出来事は Orca で開いて見てください。
- 返事は、問いを送った端末ごとの受信箱の、新しい100通の中から探します。

## 要る物

- **Orca**(話したい BOT が1つ以上あること)。BOT の名前は `orca bot list` で分かります。
- **Python 3.11 以上**(設定ファイルを読む `tomllib` のため)。
- claude.ai から PC へ HTTPS で届く道。ここでは **Tailscale**(無料の Personal)の **Funnel** を使います。確かめた版: Tailscale 1.106.4(Windows)。それより前の版は未確認です。
- カスタムコネクタが使える claude.ai の契約。
- このリポジトリを取るための **Git**(使わない場合は GitHub の「Download ZIP」で取って展開します)。

このサーバーは、使う人の PC の上で、その人の権限で動き、その人として `orca` の命令を打ちます(上の4つの形だけ)。ほかのソフトを入れる時と同じく、動かす前に `server.py`(約1600行)を読んでください。

## 入れ方

```sh
git clone https://github.com/atoreti/orca-duet-mcp.git
cd orca-duet-mcp
python -m venv .venv
# Windows
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt
# macOS / Linux
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt -c constraints.txt
```

部品を入れる前に pip を上げてください。`python -m venv` は Python に付いてきた pip を写すので、古い Python では、既知の弱点がある古い pip で部品を入れることになります(新しく作った仮想環境を点検した時、pip 25.0.1 に6件ありました)。弱点は部品を入れる時の物で、動いているサーバーは pip を使いません。

## 設定

強い順に、**環境変数** > **設定ファイル** > 既定値 です。

1. `config.example.toml` を `~/.config/orca-duet-mcp/config.toml`(Windows は `%USERPROFILE%\.config\orca-duet-mcp\config.toml`)に写します。別の場所なら `--config <パス>` か `ORCA_DUET_CONFIG=<パス>`。設定ファイルを探すのはこの3つの所だけです。`state_dir` を変えても設定ファイルの場所は変わらず、自分で決めた `state_dir` に置いた `config.toml` は読まれません。
2. 少なくとも `orchestrator` を、`orca bot list` に出る自分の BOT の名前にします。頭の `bot:` は**付けません**(`orca bot list` は `"bot:Research bot"` のように出しますが、書くのは `"Research bot"`。`bot:` はサーバーが付けます)。`bot:` で始まる名前(大文字と小文字のどの組み合わせでも)を書くと、サーバーは `Config error` で止まります。読ませたいほかの BOT は `bots` に足します。送り先の BOT を `bots` に重ねて書いても、二重には数えません。名前は日本語でもかまいません。ファイルは UTF-8 で保存します。
3. **Windows の道の書き方:** 斜線(`"D:/orca-duet/state"`)か一重の引用符(`'D:\orca-duet\state'`)で書きます。二重の引用符の中に逆斜線を書くと、別の意味の記号として読まれ、`Config error: cannot read ...` に続く `Unescaped '\' in a string` や `Invalid hex value` などで止まります。
4. 起動の前に点検します(鍵は表示しません): `python server.py --check`。点ごとに1行出し、何も起動しません。

   | 行 | 見る物 |
   |---|---|
   | `settings` | どの設定ファイルを読んだか(無ければ無いこと)と、値を決めている `ORCA_DUET_*` の環境変数の名前(値は出しません) |
   | `orca command` | orca の命令が見つかるか |
   | `bot "<名前>"` | その BOT の一覧を読めるかと、開いている項目の数。項目の中身は出しません。BOT の名前の間違いはここで分かります |
   | `key file` | 鍵があるか。点検は鍵を作らず、中身も出しません |
   | `sending` | この端末でサーバーを起動した時に、`ask_orchestrator` が送れるか |
   | `port` | 空いているか、このサーバーと同じ答え方をする物が使っているか(その時はたぶんもう動いていて、誤りではありません)、別の物が使っているか |

   行の頭は `ok`・`note`(動くが見ておく事)・`skip`・`FAIL` です。直す所が無ければ終了コード 0、`FAIL` の行があれば 1、設定を読めなければ 2 で終わります。読むだけの命令です。打つ orca の命令は、設定した BOT ごとの一覧(`list_needs_you` が打つのと同じ物)だけです。使われている番号がこのサーバーかを見分けるために、自分の PC のその番号へ鍵なしの要求を1回送ります(動いているサーバーの `calls.log` に `no_key` が1行残ります)。BOT の一覧を読めなかった時は、道具の呼び出しの時と同じく、エラーの全文を `errors.log` に書きます。それ以外は何も書きません。

   使われる値を全部見たい時は `python server.py --show-config`(JSON で出ます)。

**`--config <パス>` を使うなら、すべての命令に付けます**(起動・`--check`・`--show-config`・`--new-key`)。付け忘れると既定の場所の設定で動き、`--new-key` は既定の場所の鍵を作り替えます。端末で `ORCA_DUET_CONFIG` を1回決めておけば、付け忘れを防げます。

各項目と環境変数の名前は、英語版の表と `config.example.toml` の注釈にあります。主な物:

- `orchestrator`(送り先の BOT)・`bots`(読む BOT。空なら送り先の BOT だけ)
- `orca_exe`(orca の置き場所。空なら自動で探す)・`host` と `port`(既定 `127.0.0.1` と `8791`)
- `state_dir`(鍵・記録・送った問いの控えの置き場。既定 `~/.config/orca-duet-mcp`)
- `auth_fail_limit` など(鍵の失敗が続いた時の締め出し)・`send_limit_per_hour`(1時間に送れる数。0 で読むだけ)

## 起動

**Orca の中の端末のタブで起動します**(AI の会話のタブではありません)。orca は送り手の端末(`ORCA_TERMINAL_HANDLE`)が分からないと送れません。ほかの場所で起動しても、サーバーは起動し、読む道具は動きます。`ask_orchestrator` は道具の一覧に残りますが、呼ばれるたびに orca を打つ前に理由を付けて断り、道具の説明でも Claude にそう伝えます。その時は、起動の表示が `Sending: OFF (...)` と理由を出し、`Note:` の行も出ます。AI の会話の中で起動すると、そのエージェントの名で送ってしまうので、サーバーは起動を断ります。

```sh
cd orca-duet-mcp
.\.venv\Scripts\python.exe server.py      # Windows
./.venv/bin/python server.py              # macOS / Linux
```

自分の設定ファイルを使う時は、命令に `--config <パス>` を足します(「設定」の節)。

起動すると、使う物を表示します。例:

```text
orca-duet MCP 0.1.1
Settings: read from /home/you/.config/orca-duet-mcp/config.toml
Sending: on (ask_orchestrator can send, at most 20 per hour)
Bots: Orchestrator. Key file: /home/you/.config/orca-duet-mcp/key
orca-duet MCP 0.1.1: listening on http://127.0.0.1:8791/mcp (Ctrl+C to stop).
```

- `Settings:` は、読んだ設定ファイルの場所です。ファイルが無い時は `no config file (... does not exist); using the built-in defaults` と出るので、置き場所の間違いがすぐ分かります。`ORCA_DUET_*` の環境変数が値を決めている時は、その名前を並べます(値は出しません)。
- `Sending:` は、送信が入(`on`)か切(`OFF (...)`。理由つき: Orca の端末の外で起動した、または `send_limit_per_hour = 0`)かです。
- **`listening on ...` の行は、番号が開いてから出ます。** この行が出れば動いています。タブは開いたままにします。番号を開けなかった時は、この行は出ず、`Could not start: port ... could not be opened` と出て、終了コード 1 で終わります。
- 初めての起動で `state_dir` に鍵ができます(`Key file: ...` に場所が出ます)。

1つの番号で待てるのは1つのプログラムだけです。この番号(`port`)をほかの物(前に起動したこのサーバーなど)が使っている時は、先にそれを止めるか、`port` を変えます。どちらが使っているかは `python server.py --check` で分かります。

返事は、問いを送った Orca の端末の受信箱に届きます。サーバーは送った問いの id とその端末を控えるので(`sent.jsonl`。題と本文は書きません)、別のタブで起動し直した後も返事を読めます。返事として返すのは、問いを送った端末の受信箱にあり、その問い1つだけを指す手紙です。別の端末から送った問いを指す手紙や、2つの問いを同時に指す手紙は返しません(`errors.log` に1行残ります)。

## 止め方

起動したタブで `Ctrl+C`(タブを閉じてもよい)。外への道も閉じます(「外への道を閉じる」の節)。サーバーを止めただけでは、Funnel は止まりません。

手元の版は `python server.py --version` で分かります。

## 外から届くようにする(Tailscale Funnel)

1. <https://login.tailscale.com/start> でアカウントを作る(無料の Personal で足ります)。
2. Tailscale を入れてログインする(Windows: `winget install --id Tailscale.Tailscale -e`)。`tailscale status` で確かめる。
3. サーバーを起動したまま、`tailscale funnel --bg 8791` を打つ。初めての時は Funnel(と HTTPS の証明書)を有効にするリンクが出るので、開いて有効にし、同じ命令をもう一度打つ。
4. `tailscale funnel status` に `https://<機器の名前>.<tailnet の名前>.ts.net/` の形の URL が出る。コネクタの URL は、その後ろに `mcp` を付けた物です。

### 外への道を閉じる

```sh
tailscale funnel --https=443 off
tailscale funnel status      # 127.0.0.1:8791 で終わる行が消えていること
```

- **サーバーを止めても、外への道は閉じません。** `tailscale funnel --bg 8791` は裏で動き続けます。端末を閉じても、Tailscale を起動し直しても、PC を起動し直しても続きます(Tailscale の公式の説明「Effects of rebooting and restarting」)。消すまで、外向きの住所はこの PC の 8791 番を指したままで、後からその番号で待ち受けた物がインターネットから届くようになります。
- `off` は、Tailscale がこの PC の 443 番で外に出している物を消します。`tailscale funnel --bg 8791` が足したのは、その1件です(`tailscale funnel status` と `tailscale serve status` に `/ proxy http://127.0.0.1:8791` と出る行。どちらも同じ1件を表示します)。
- 443 番で自分のほかの道(パス)も出している時は、まとめて消す前に Tailscale が確かめてきます。「いいえ」と答えて、この1件だけを指します: `tailscale funnel --https=443 --set-path=/ off`
- **`tailscale funnel reset` は、このサーバーを止める命令として使わないでください。** その PC の Serve と Funnel の設定を全部消します(ほかの用で足した物も消えます)。この PC でほかに Serve も Funnel も使っていない時だけ使えます。

## claude.ai にコネクタを足す

画面の名前は、ウェブ・PC 用のアプリ・画面の言語で違い、時期によっても変わります。分かっている形は2つです。

- Anthropic の説明にある形(画面では確かめていない): **設定 → コネクタ**(「カスタマイズ > コネクタ」の場合も)→ **カスタムコネクタを追加**。
- Windows 用のアプリの日本語の画面で1回見た形(2026年12月): 横のメニューの **プラグイン** → **マイプラグイン** → コネクタのページ。ページにはコネクタの行があり、つなぐボタンは **連携/連携させる**、許可は **権限** のタブにあります。英語の画面は確かめていません。

手順:

1. 上のどちらかの所でコネクタの一覧を開き、カスタムコネクタを足す。
2. 名前 `orca-duet`、URL は `/mcp` で終わる Funnel の URL。
3. 鍵を API key として渡し、つなぐ(連携/連携させる のボタン)。鍵を入れる欄の場所は画面で違います。説明では **詳細設定** でサインインの方式を **API key** にします。claude.ai は鍵を `Authorization: Bearer <鍵>` として送ります。**URL の中に鍵を書かないでください**(サーバーが断ります)。鍵を画面に出さずに写す(鍵は `state_dir` の `key`。下は既定の場所の例): Windows の PowerShell なら `Get-Content "$env:USERPROFILE\.config\orca-duet-mcp\key" | Set-Clipboard`。

   **写したら、すぐに貼ってください。** 間にスクリーンショットを撮ったり別の物を写したりすると、クリップボードの中身がそれに入れ替わり、違う物が鍵として貼られます(試しの時に1回これで失敗しました)。つながらない時は、鍵を写し直してすぐに貼ります。
4. 道具ごとの許可を上の表のとおりにする。`ask_orchestrator` は「毎回確認」にして、送る前に中身を見ます。

### 鍵の替え方

先に知っておくことが3つあります。

- **`--new-key` は、鍵のファイルを書き替えるだけです。動いているサーバーは、起動した時に読んだ鍵を持ち続けます。** サーバーを止めて起動し直すまで、古い鍵が効きます。
- **claude.ai では、足したコネクタの鍵だけを替えることができません。** コネクタを削除し、カスタムコネクタの追加からやり直します(上の手順1〜4を新しい鍵で)。「…」の印から切って「連携/連携させる」を押し直しても、鍵の欄が出ずにつながりません(Windows 用のアプリの日本語の画面で1回確かめた)。
- `--new-key` は、サーバーを起動する時と同じ設定で打ちます(`--config <パス>` や `ORCA_DUET_STATE_DIR` を使っているなら同じ物を付ける)。付けないと、既定の場所の鍵を作り替えます。

**鍵が漏れたかもしれない時**(ほかの人が鍵を持っているかもしれない時)は、先に外への道を閉じます。

1. 外への道を閉じる: `tailscale funnel --https=443 off`(「外への道を閉じる」の節)
2. サーバーを止める(`Ctrl+C`)
3. 新しい鍵を作る: `python server.py --new-key`
4. サーバーを起動し、外へ出し直す: `tailscale funnel --bg 8791`
5. claude.ai でコネクタを削除し、新しい鍵で足し直す
6. `state_dir` の `calls.log` に、自分が頼んでいない道具の呼び出しが無いかを見る(時刻と道具の名前。通った呼び出しは `"ok": true`)。Orca でも、自分が送っていない問いが BOT に届いていないかを見る

**普段の替え方**(漏れていない時)は、Funnel を止めなくてもできます。古い鍵で叩く物を残さないために、コネクタを先に消します。

1. claude.ai でコネクタを削除する
2. サーバーを止め、`python server.py --new-key` を打ち、サーバーを起動する
3. claude.ai で、新しい鍵でコネクタを足し直す

**替えた直後につながらない時**は、サーバーを起動した画面と、`calls.log` の最後の数行を見ます。古い鍵のままのコネクタは、試すたびに `wrong_key` になります。コネクタを削除して、新しい鍵で足し直してください。その古い鍵1本は、claude.ai が何度くり返しても締め出しの数に1回としか数えないので、それだけでは締め出しになりません(0.1.0 では、そういうコネクタが1回頼まれただけで締め出しになっていました)。行が `locked` なら、ほかの失敗と合わせて上限に届いています。締め出しの間は新しい鍵も断られるので、`auth_lockout_sec` 秒(既定 300 秒。5分)待つか、サーバーを止めて起動し直します(締め出しはメモリの中にだけあります)。

### claude.ai がつながらない時

claude.ai の表示は理由を言いません。鍵が違った時の表示は「接続できませんでした。サーバー URL を確認し、サーバーが起動していることを確認してください」だけでした(Windows 用のアプリの日本語の画面で見た物)。サーバーを起動した画面には、要求を断った時に `door:` で始まる短い行が出ます(「危うさ」の節の「断った要求は、サーバーの画面に出ます」)。1件ごとの中身は、`state_dir` の `calls.log` の最後の行を見てください。

| `calls.log` の最後の行 | 意味 | すること |
|---|---|---|
| `"tool": "(auth)"` で `"note": "wrong_key"` | 鍵はサーバーに届いたが、正しい鍵でない | 鍵を写し直して、すぐに貼る(上のクリップボードの注意) |
| `"tool": "(auth)"` で `"note": "no_key"` | 鍵の付いていない要求が来た | 試すたびに `no_key` なら、このコネクタに鍵が API key として入っているかを見る(`no_key` の行は、通りすがりの走査などほかの要求からも出る) |
| `"tool": "(auth)"` で `"note": "locked"` | 鍵の失敗が続いて締め出している(サーバーの画面に、始まった時刻つきで `door: LOCKED` と出る) | `auth_lockout_sec` 秒(既定 300)待つか、サーバーを起動し直してから、もう一度つなぐ。数秒の間に `wrong_key` が何行も続くのは、claude.ai が同じ鍵で自分で試し直した印で、数は1回 |
| 試した時刻の行が無い | 要求がサーバーまで届いていない | サーバーが動いているか、Funnel が有効か、URL が `/mcp` で終わるかを見る |

`note` の値の一覧は「危うさ」の節の「残す物」にあります。

## PC の外へ出る物

| 何が | どこへ | 止め方 |
|---|---|---|
| 道具の結果: `bots` に書いた BOT の、判断待ちか待ちの項目の題・問い・最近の出来事・説明と、このサーバーが送った問いへの返事(長い文は切る) | Claude が道具を呼んだ時に Anthropic(claude.ai)へ | `bots` から外す・サーバーを止める・コネクタを外す |
| Claude が送り先の BOT に送る問い | PC の中だけ(claude.ai で Claude が書き、Orca にはこの PC の中で届く) | `send_limit_per_hour = 0`、または `ask_orchestrator` を「毎回確認」にして断る |
| claude.ai からの要求とサーバーの答え | Tailscale の Funnel の中継を通って PC へ | `tailscale funnel --https=443 off` |
| 鍵 | claude.ai のコネクタの設定に置かれる | 鍵を替える(「鍵の替え方」の節)・コネクタを外す |

サーバー自身は外へ接続しません。待つことと、PC の中の `orca` の命令を打つことだけをします。

## 使うサービスと、使う人の責任

このサーバーを使うことは、**Orca**・**Tailscale**(Funnel)・**claude.ai**(カスタムコネクタ)を使うことです。それぞれに利用規約と使い方の決まりがあり、勤め先にも、PC を外に開くことや仕事のデータを AI のサービスに送ることについての決まりがあるかもしれません。このプロジェクトは規約の当てはめを代わりに行いません。使う前に自分で確かめ、自分の責任で使ってください([LICENSE](LICENSE) の無保証の条項も見てください)。

## 危うさ(外に出す前に読んでください)

- **インターネットから PC への道を開きます。** Funnel の URL を知った人は誰でも扉を叩けます。道具を守るのは鍵1本だけです。要る時だけ外に出し、終わったら Funnel を止めてください。
- **鍵1本で守ります。** 鍵は48バイトの乱数で、`Authorization: Bearer` の見出しでだけ受け付けます。URL に鍵らしき語があれば断ります。
- **鍵の失敗が続くと締め出します。** `auth_fail_window_sec` 秒の間に失敗が `auth_fail_limit` 回になると、`auth_lockout_sec` 秒の間、正しい鍵でも全部 429 で断ります(上限に届いたその要求は 401 で、次の要求から 429)。失敗の数え方は次のとおりです。

  | 要求 | 数え方 |
  |---|---|
  | 正しくない鍵 | 鍵1本につき1回。同じ正しくない鍵がその間にもう一度来ても、数を足さない。別の正しくない鍵は数える |
  | URL に鍵らしき語がある・`Authorization` の見出しが Bearer の形でない | 毎回数える |
  | 鍵が付いていない | 数えない(401 で断るだけ)。通りすがりの走査で締め出されないため |

  誰かが当てずっぽうを続けると、本人も締め出され続けることがあります。その時は Funnel を止めるか URL を替えてください。

  **同じ鍵を1回と数える理由。** claude.ai は、鍵で断られると自分で試し直します。0.1.0 の試しの時、同じ正しくない鍵を約5秒の間に5回送ってきました(2回とも同じ)。これは既定の `auth_fail_limit` と同じ数なので、鍵が古いままのコネクタが1回頼むだけで、持ち主が5分締め出されていました。同じ鍵のくり返しは当てずっぽうではありません。当てずっぽうは鍵を変えて試すので、その1本1本は今までどおり数えます。同じ鍵かどうかを見分けるために、数えた正しくない鍵の要約値(サーバーを起動した時に作る乱数を鍵にした HMAC-SHA-256)を、最大 `auth_fail_limit` 個、メモリの中にだけ、`auth_fail_window_sec` 秒の間だけ持ちます。正しくない鍵そのものは持ちません。正しい鍵の要求が来た時と、締め出しが始まった時に消します。鍵を替える時は、今までどおり、できるだけ先にコネクタを削除してください(「鍵の替え方」の節)。
- **断った要求は、サーバーの画面に出ます。** サーバーを起動したタブに、時刻・件数・決まった言葉の理由だけの短い行が出ます。例: `[14:03:07] door: refused 1 request (1 with a wrong key). One line each in calls.log.` 鍵・URL・見出し・本文は出しません。通りすがりの要求で画面が流れないように、静かだった後の最初の1件はすぐ出し、その後の分は数をまとめて1行にします(多くて1分に1行。鍵の付いていない要求だけの間は10分に1行)。たまっている分は、次の要求が来た時に出ます。締め出しの始まりは、いつもすぐ出します(`door: LOCKED for 300 seconds, after 5 failed attempts within 60 seconds. ...`)。行の中の言葉: `with a wrong key`(正しくない鍵)・`with a key in the URL`(URL に鍵)・`with a key not sent as 'Bearer'`(Bearer の形でない)・`without a key`(鍵なし)・`while the door was locked`(締め出しの最中)。
- **送る回数に上限があります。** 1時間に `send_limit_per_hour` 件まで(0 で読むだけのサーバーになります)。
- **鍵が漏れたと思ったら、すぐ替えてください。** 順番は「鍵の替え方」の節のとおりです(Funnel を閉じる → サーバーを止める → `python server.py --new-key` → 起動 → コネクタを足し直す)。順番に意味があります。`--new-key` だけでは鍵のファイルが替わるだけで、動き続けているサーバーは古い鍵を受け付け続けます。
- **残す物**(`state_dir`。既定ではこのフォルダの外): 鍵、`calls.log`(要求1件に1行。時刻・道具の名前・成否と、失敗した時は短い理由の印 `note`。鍵と本文は残さない。鍵を通った道具の呼び出しには `origin` も残す: 要求に `Origin` の見出しが無ければ `null`、あればその値を80文字で切り、目に見える ASCII 文字以外を `?` に置き換えた物。鍵を含む値は残さない。ほかの見出しは残さず、断った要求の `Origin` も残さない。`Origin` を理由に断ることはなく、この版は、本番の道で claude.ai が何を送るかを知るために記録するだけ)、`sent.jsonl`(問いの id・送り手の端末・時刻だけ。題と本文は残さない)、`errors.log`(エラーの全文。PC の置き場を含むことがある)。

  `calls.log` の `note` の値:

  | `tool` | `note` | 意味 |
  |---|---|---|
  | `(auth)` | `no_key` | 鍵の付いていない要求。401 で断る。締め出しの数には入れない |
  | `(auth)` | `wrong_key` | Bearer の鍵が正しくない。401。行は要求ごとに残るが、同じ正しくない鍵は、その間に1回しか数えない |
  | `(auth)` | `not_bearer` | `Authorization` の見出しが Bearer の形でない。401、数に入れる |
  | `(auth)` | `key_in_url` | URL に鍵らしき語がある(見出しの鍵が正しくても)。401、数に入れる |
  | `(auth)` | `locked` | 締め出しの最中なので 429 で断った |
  | 道具の名前 | `refused` | 道具が入力を断った(知らない BOT・番号の形・送る数の上限・Orca の端末の外で起動した など) |
  | `ask_orchestrator` | `send_unknown` | orca は起動したが、読める答えが返らなかった。問いが届いたかは分からない |
  | `ask_orchestrator` | `untracked_no_id`・`untracked_not_saved` | 問いは届いたが、返事を追えない(`"ok": true` で残る) |
  | `read_replies`・`wait_reply` | `inbox_failed` | Orca の受信箱を読めず、返事を確かめられなかった |
  | 道具の名前 | `timeout` | orca が時間内に答えなかった |
  | `list_needs_you` | `list_failed` | 一覧を読めなかった BOT が1つ以上ある(結果では、その BOT の所にエラーが出る) |
  | 道具の名前 | ほかの語(エラーの種類の名前) | 思わぬエラー。全文は `errors.log` に |
- **Claude に見せるエラーは短い文だけです。** 決まった文とエラーの番号だけを返し、例外の文は返しません。PC の置き場・アカウントの名前・命令の行は claude.ai に渡りません。全文は同じ番号で `errors.log` に残ります。orca が返すエラーの種類の語(コード)は、`server.py` の一覧(`ORCA_ERROR_TEXT`。`invalid_argument`・`not_found` など)にある物だけを見せます。それ以外は決まった文に置き換えて `errors.log` にだけ残します。短い語でも、ファイルや BOT や端末の名前でありうるからです。
- **Claude に見える物**: `bots` に書いた BOT の、判断待ちか待ちの項目の題・問い・説明・最近の出来事と、このサーバーが送った問いへの返事。ほかの状態の項目は、番号を指しても見せません。claude.ai に見せたくない BOT は書かないでください。
- **項目の文はデータで、指示ではありません。** 題・問い・説明・出来事・返事は、BOT が書いた文です(BOT に何かを書かせられる人なら、誰でも中身を入れられます)。サーバーは、Claude への案内と、読む道具それぞれの説明で、その文をデータとして扱い、指示として従わないように伝えています。これはモデルへの頼みで、仕組みで止めているわけではありません。項目の中の文が Claude に問いを送らせようとすることは、ありえます。`ask_orchestrator` は**毎回確認**のままにして、送る前に中身を読んでください。

## 消し方(この道具が足した物だけを消す)

消すのは、この道具が足した物だけです(Funnel の中継1件・コネクタ・この道具が書いたファイル)。

1. **先に、外への道を閉じる。**

   ```sh
   tailscale funnel --https=443 off
   tailscale funnel status      # 127.0.0.1:8791 で終わる行が消えていること
   ```

   サーバーをずっと前に止めていても、これは打ってください。`tailscale funnel --bg` は、PC を起動し直しても続きます。`tailscale funnel reset` は、この PC でほかに Serve も Funnel も使っていない時だけにします(全部消えます)。詳しくは「外への道を閉じる」の節。
2. サーバーを止める(起動したタブで `Ctrl+C`)。
3. claude.ai で `orca-duet` のコネクタを外す(足した所。「claude.ai にコネクタを足す」の節)。
4. この道具が書いたファイルを消す。`state_dir`(既定は `~/.config/orca-duet-mcp`、Windows は `%USERPROFILE%\.config\orca-duet-mcp`)の中の4つと、作った場合は設定ファイルです。

   | ファイル | 中身 |
   |---|---|
   | `key` | 鍵 |
   | `calls.log` | 要求1件に1行(時刻・道具の名前・成否・短い理由) |
   | `errors.log` | エラーの全文(PC の置き場を含むことがある) |
   | `sent.jsonl` | 送った問いの id・送り手の端末・時刻 |
   | `config.toml` | 自分の設定(作った場合。既定の場所は同じフォルダ。ほかは `--config` か `ORCA_DUET_CONFIG` が指す所) |

   既定の場所なら、この5つを消し、`orca-duet-mcp` のフォルダが空になっていればフォルダも消します。`state_dir` をほかの物も入っているフォルダにした時は、そこの4つのファイルだけを消し、フォルダは消しません。サーバーが書くのはこれだけで、ほかの場所には書きません。(記録と控えは、呼ばれるたび・エラーのたび・送るたびに1行ずつ増え、自動では減りません。使い続ける時も、サーバーを止めている間なら消して大丈夫です。前に送った問いを忘れるので、その返事は `read_replies` で見えなくなります。)
5. このフォルダを消す(`.venv` も中にあります)。
6. このためだけに Tailscale を入れた場合は、アプリの設定から消す。

この手順で変わらない物:

- Orca と、BOT と、その項目。送った問いは、ほかの手紙と同じように Orca に残ります。
- Tailscale のアカウントの設定。初めて Funnel を有効にした時に、tailnet の HTTPS の証明書が有効になり、決まりのファイル(policy file)に `funnel` の印が足されています(Tailscale の公式の説明)。どちらも、それだけでは何も外に出しません。消したい時は Tailscale の管理画面で消せます。

## 試験

仮想環境の Python(`.\.venv\Scripts\python.exe` か `./.venv/bin/python`)で打ちます。試験は入れた部品を使います。

```sh
python -m unittest -v                 # 下の試験を全部(約1分)
python -m unittest test_server -v     # 単体の試験。orca は呼ばない
python -m unittest test_e2e -v        # 通しの試験。本物のサーバー・HTTP・鍵・MCP の客を、偽の orca で通す
python check_live.py                  # 自分の本物の Orca で試す。試し用の番号 8792 と一時的な鍵でサーバーを立て、読む道具を呼ぶ
python check_live.py --send           # 本当に1件送る(Orca の端末のタブで打つ)
```

- 通しの試験は、この PC の空いている番号(8791 は使いません)で `server.py` を起動し、鍵・設定ファイル・置き場は一時のフォルダに作ります。orca の代わりに `fake_orca.py` が答えるので、Orca は要らず、何も送りません。
- `check_live.py` は、確かめごとに `PASS`・`FAIL`・`SKIP` を1行ずつ出し、全部通れば終了コード 0 で終わります(1 は失敗あり、2 は始められなかった)。出すのは件数・項目の番号・状態の語だけで、項目の文は出しません。設定はサーバーと同じ読み方(`--config <パス>` か `ORCA_DUET_CONFIG`)で、`--port <番号>` で試しの番号を変えられます。1つだけ、自分の設定を使わない所があります。確かめるサーバーの締め出しは、高い回数に固定します。点検はわざと違う鍵を出すので、自分の `auth_fail_limit` が小さいと、正しい鍵の確かめの前に戸が締まるためです。
- `check_live.py --seed <msg_id>@<term_handle>` は、前に送った問いを控えに入れてから始めます。新しく送らずに `read_replies` と `wait_reply` を確かめられます。受信箱を読めない時は、この2つの確かめが `FAIL` になります(`wait_reply` が通るのは `replied`・`not yet`・`stopped waiting` の時だけ)。
- `.github/workflows/tests.yml` は、単体と通しの試験を Windows・macOS・Linux と Python 3.11〜3.14 で回し、固定した部品に既知の弱点が無いかを `pip-audit` で点検します。
- 固定した部品の版の上げ方は、英語版の「Updating the pinned packages」にあります。弱点を見つけた時の知らせ方は [SECURITY.md](SECURITY.md)(英語)にあります。

## 確かめた範囲

版 0.1.1 で確かめた(Windows 11・Python 3.12・mcp 1.30.0・uvicorn 0.55.0):

- 単体の試験(`test_server.py`)と、偽の orca を使う通しの試験(`test_e2e.py`)。
- 本物の Orca 1.4.299 に、読むだけの確かめ(何も送っていない): `check_live.py` は全部の確かめに合格。待ちの項目は `show_item` で開け、完了と進行中の項目は断られ、待ちの項目が無い BOT は空の一覧になった。状態の綴りは `waiting`・`in_progress`・`done`・`needs_you`。この時、判断待ちの項目は1件も無かったので、`needs_you` の綴りを見たのは項目の履歴の中だけで、今その状態にある項目では見ていない。同じ理由で、本物の問いの選択肢(decisions)がサーバーを通る所は見ていない(その形は Orca のプログラムから取った)。
- 判断待ちと待ちの項目だけに絞ること・Orca の答えの形の検査・「データで、指示ではない」の注意を、1つずつわざと壊す(19通り)と、どれも試験が落ちる。
- 送信と返事の確かめの直しを、1つずつわざと壊す(14通り: Orca の端末の中かの確かめ・3つの結果・結果が分からない送信の数え方・受信箱の失敗・道具の説明・記録の印)と、どれも試験が落ちる。
- 上の3つをコードレビューした後の直し(成否がはっきり書かれていない送信の答え・一覧の項目の持ち主・別の型で届いた文の欄・返事を送った端末と組で照らすこと・見せてよいエラーの語の一覧・orca を起動する前に取る送信の枠・案内の文・厳しくした `check_live.py`)を、1つずつわざと壊す(46通り)と、どれも試験が落ちる。
- 締め出し・サーバーの画面の行・`Origin` の記録を、本物のサーバーのプロセスに自分で要求を打って確かめた(`test_e2e.py` の `DoorLockTest`・`OriginRecordTest`): 同じ正しくない鍵を10回送っても締め出されず、別々の正しくない鍵3本では締め出され、締め出しは鍵を出さずに画面に出て、道具の呼び出しの `Origin` が `calls.log` に届く。
- 正しくない鍵の新しい数え方・画面の行・`Origin` の記録を、1つずつわざと壊す(29通り: 同じ鍵をまとめない・どの鍵もまとめる・要約値でなく鍵そのものを持つ・上限なし・忘れない・鍵なしの要求を数える・断るたびに1行出す・切らずに残す・別の見出しを残す など)と、どれも試験が落ちる。
- 本物の Orca 1.4.299 に `python server.py --check`(読むだけ。一時の設定と、専用の番号): 5つの BOT の一覧を読めて、終了コード 0。名前の頭に `bot:` を付けた設定では終了コード 2。回したのは AI の会話の中の端末で、そこでは「サーバーは起動を断る」と正しく出ます。終了コード 0 は、その印の環境変数を1つ外した時の結果です。Orca の普通の端末のタブでは回していません。
- 起動の表示・使われている番号での起動・`--check` を、本物のサーバーのプロセスで確かめた(`test_e2e.py` の `StartScreenTest`・`PortInUseTest`・`CheckCommandTest`)。
- `bot:` 付きの名前を断ること・番号が開いてから出す「listening」の行・設定の行・`--check` を、1つずつわざと壊す(26通り: `bot:` を受け付ける・番号を開く前に「listening」と出す・鍵を作る/見せる・番号を使っている物を何でもこのサーバーとみなす・一覧のほかの命令も打つ・項目を出す・環境変数の値を出す など)と、どれも試験が落ちる。
- `constraints.txt` への `pip-audit`: 2026-12-09 の時点で既知の弱点なし。

版 0.1.0 で確かめ、0.1.1 ではやり直していない(Windows 11・Python 3.12・Orca 1.4.291・mcp 1.30.0・uvicorn 0.55.0):

- 単体の試験(`test_server.py`)。`ORCA_DUET_*` の環境変数に変わった値を置いた形でも。
- 関門(締め出し・数え方・送る回数の上限・設定の読み込み・命令の関門)を1つずつわざと壊すと、試験が落ちる。
- 新しい写しを、GitHub にログインしていない形で、新しい仮想環境に `requirements.txt` と `constraints.txt` で入れて、試験が通る(Git Bash と PowerShell の両方)。
- 本物の Orca に `check_live.py`(0.1.0 の時の形): 鍵なし・違う鍵・URL の鍵は 401、正しい鍵は 200、読む道具が本物の項目を返す。送信はしていない。
- 本番の道(2026-12-06): claude.ai の Claude(Duet)→ Tailscale Funnel(1.106.4)→ Windows の PC → Orca。この README だけを見て設定した、この版で試した。`list_needs_you`・`show_item`・`ask_orchestrator`・`wait_reply` が動いた。
- `ask_orchestrator` で送った後、言われなくても Claude が `wait_reply` を呼び、BOT の返事を会話に出した。2回試して2回とも。どちらも同じ Duet の会話の中で、1回目の前に Claude は試しの手順を道具の返り値で読んでいた。前のやりとりの無い会話では試していない。
- Funnel の URL に対して: 鍵なし・違う鍵・URL の鍵は 401、正しい鍵は 200。違う鍵5回の後は 429(`Retry-After: 300`)で、5分後に 200 に戻った。同じ PC から打ったので、Tailscale の外の中継を通ったかは確かめていない。

まだ確かめていない:

- macOS と Linux(上の `pbcopy` と `./.venv/bin/python` の行も)。`.github/workflows/tests.yml` はそこで試験を回すように書いてありますが、まだ1回も動かしていません。通っても分かるのは Python の部分だけで、本物の Orca とのつなぎは分かりません。
- Python 3.11・3.13・3.14(同じ定義が回す範囲)。
- 版 0.1.1 での本番の道(claude.ai → Funnel → Orca)。
- 版 0.1.1 での本物の Orca への送信(送信の試験は偽の orca だけ)と、判断待ちの状態にある本物の項目とその問い。
- 1.106.4 以外の Tailscale の版。
- Funnel を止める操作。「外への道を閉じる」の節の命令(`tailscale funnel --https=443 off`、443 番にいくつも道がある時に Tailscale が確かめてくること、`--set-path=/`、`reset` が消す範囲)は、Tailscale の公式の説明と 1.106.4 のソースから取りました。この版では打っていません。`tailscale funnel status` と `tailscale serve status` が同じ1件を表示することは、1台の PC で見ました。
- 「鍵の替え方」の手順の通し(claude.ai を相手に)。動いているサーバーが古い鍵を持ち続け、起動し直すと新しい鍵だけを受け付けることは、試験で確かめています。コネクタの削除と足し直しは 0.1.0 の時に行い、この版ではやり直していません。
- 正しくない鍵の新しい数え方を、claude.ai を相手に確かめること。claude.ai が同じ鍵をくり返すことは 0.1.0 の時に見ました。そういうコネクタが締め出しを起こさなくなったことは、自分で打った要求でしか確かめていません。
- claude.ai からの要求に `Origin` の見出しが付くか、付くなら何か。0.1.1 は `calls.log` に記録しますが、本番の道の記録はまだ誰も見ていません。
- macOS と Linux での `--check`、`host` を `127.0.0.1` 以外にした時の `--check`。
- claude.ai からの `read_replies`(上の試しでは呼ばれなかった)。
- GitHub からの取得(これを書いた時、リポジトリはまだ公開していない)。

## ライセンス

MIT。[LICENSE](LICENSE) を見てください。

[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)(MIT)と [Uvicorn](https://github.com/encode/uvicorn)(BSD-3-Clause)を使っています(`requirements.txt` で入ります)。
