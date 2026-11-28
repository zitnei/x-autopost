@echo off
rem Windows タスクスケジューラから15分おきに呼ぶ用。本番投稿します。
cd /d "%~dp0"
python -m xbot run --live
