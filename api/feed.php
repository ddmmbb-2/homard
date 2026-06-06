<?php
// 強制回傳格式為 JSON
header('Content-Type: application/json; charset=utf-8');

// 自動抓取外部傳來的 GET 參數（如 category, since_ts, limit）並重組成 Query String
$query_string = http_build_query($_GET);

// 組合內部 Python 引擎的請求網址
$python_backend = 'http://YOUR_PYTHON_SERVER_IP:25577/api/internal/feed';
if (!empty($query_string)) {
    $python_backend .= '?' . $query_string;
}

// 初始化 cURL
$ch = curl_init($python_backend);
curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
// 讀取資料庫可能稍微花點時間，這裡給 10 秒超時
curl_setopt($ch, CURLOPT_TIMEOUT, 10); 

// 執行請求
$response = curl_exec($ch);
$http_code = curl_getinfo($ch, CURLINFO_HTTP_CODE);

// 錯誤處理
if (curl_errno($ch)) {
    http_response_code(502);
    echo json_encode(["detail" => "The internal AI engine is currently offline."]);
} else {
    // 回傳 Python 準備好的貼文列表 JSON
    http_response_code($http_code);
    echo $response;
}

curl_close($ch);
?>