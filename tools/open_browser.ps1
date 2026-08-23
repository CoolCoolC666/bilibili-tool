# open_browser.ps1 - v3.1.2 新增
# 用途：等 Flask 启动后自动打开浏览器
# 调用：start /min "" powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0tools\open_browser.ps1"
#
# 设计：
# 1. 轮询 127.0.0.1:5050 端口（最多 30 秒）
# 2. 端口一通立即用默认浏览器打开 URL
# 3. 失败 30 次后静默退出（不弹错误窗口）
# 4. 隐藏窗口（不被用户看到）

$port = 5050
$maxAttempts = 30
$delaySeconds = 1

for ($i = 0; $i -lt $maxAttempts; $i++) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect('127.0.0.1', $port)
        $client.Close()
        # 端口通了 → 打开浏览器
        Start-Process "http://127.0.0.1:$port"
        exit 0
    } catch {
        # 端口还没起来，等 1 秒重试
        Start-Sleep -Seconds $delaySeconds
    }
}

# 30 秒都没起来（Flask 启动失败？）→ 静默退出
exit 1
