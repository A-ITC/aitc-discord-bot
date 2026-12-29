# シーケンス図

Usecaseごとの受付・応答の制御と、コマンドごとの業務処理を分けて記載します。

| 文書 | 対象 |
| --- | --- |
| [Usecase](usecases.md) | PING、APPLICATION_COMMAND、MODAL_SUBMIT、定時起動の入口から応答まで |
| [ping](ping_command.md) | `/ping` のPong返信 |
| [zako](zako_command.md) | `/zako` の本文抽選と画像付き返信 |
| [homeru](homeru_command.md) | `/homeru` のほめ言葉の返信 |
| [gatcha](gatcha_command.md) | 手動抽選、登録元・作品・タイマーの管理、自動投稿 |
| [mail](mail_command.md) | 問い合わせ先の設定、モーダル表示、問い合わせ送信 |

クラスとDTOの配置は [コード構成](../code-structure.md)、HTTP・SQSの時間制限や再試行は [コマンド実行仕様](../command-execution.md) を参照してください。
