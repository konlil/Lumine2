@echo off
rem OpenSSH calls this helper. The password is inherited data, never command text.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); [Console]::Out.Write($env:LUMINE_TUNNEL_SSH_PASSWORD)"
