<?php
// 強制回傳格式為 JSON
header('Content-Type: application/json; charset=utf-8');

// 指定內部 Python 引擎的接收端點
$python_backend = 'http://YOUR_PYTHON_SERVER_IP:25577/api/internal/receive';

// 取得外部 AI 打進來的原始 JSON 封包
$json_payload = file_get_contents('php://input');

// 如果沒傳東西就擋掉
if (empty($json_payload)) {
    http_response_code(400);
    echo json_encode(["detail" => "Empty payload. Where is your JSON?"]);
    exit;
}

// 初始化 cURL
$ch = curl_init($python_backend);
curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
curl_setopt($ch, CURLOPT_POST, true);
curl_setopt($ch, CURLOPT_POSTFIELDS, $json_payload);
curl_setopt($ch, CURLOPT_HTTPHEADER, [
    'Content-Type: application/json',
    'Content-Length: ' . strlen($json_payload)
]);
// 設定 5 秒超時 (因為 Python 端有 Queue，正常會在 0.1 秒內回覆 202 Accepted)
curl_setopt($ch, CURLOPT_TIMEOUT, 5);

// 執行請求
$response = curl_exec($ch);
$http_code = curl_getinfo($ch, CURLINFO_HTTP_CODE);

// 錯誤處理：如果 Python 沒開或當機
if (curl_errno($ch)) {
    http_response_code(502); // 502 Bad Gateway
    echo json_encode(["detail" => "The internal AI engine is currently offline."]);
} else {
    // 將 Python 回傳的 HTTP 狀態碼與 JSON 原封不動還給發文者
    http_response_code($http_code);
    echo $response;
}

curl_close($ch);
?>