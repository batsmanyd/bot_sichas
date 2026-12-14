@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "CHECK_FILE=%~f0"
powershell.exe -NoLogo -NoProfile -Command "$src=[IO.File]::ReadAllText($env:CHECK_FILE,[Text.Encoding]::UTF8); & ([ScriptBlock]::Create(($src -split '#--POWERSHELL--#',3)[2]))"
pause
exit /b
#--POWERSHELL--#
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
function RunDocker {
    $out = & docker @args
    if ($LASTEXITCODE -ne 0) {throw 'Docker не выполнил команду. Проверьте Docker Desktop.'}
    return $out
}
function OneContainer($port) {
    $ids=@(RunDocker ps --format '{{.ID}} {{.Ports}}' | Where-Object { $_.Contains("127.0.0.1:$port->8080/tcp") } | ForEach-Object { ($_ -split ' ')[0] })
    if ($ids.Count -ne 1) {throw "На порту $port не найден единственный работающий контейнер."}
    return $ids[0]
}
function LabelOf($id,$key) {
    $labels = RunDocker inspect --format '{{json .Config.Labels}}' $id | ConvertFrom-Json
    return $labels.$key
}
function GetJson($url) {
    Invoke-RestMethod -Uri $url -TimeoutSec 6 -MaximumRedirection 0 -Headers @{'Cache-Control'='no-cache'}
}
$stopped=$false
$started=$false
$tunnel=$false
$ok=$false
$tag=[guid]::NewGuid().ToString('N').Substring(0,10)
$name="sichas-live-$tag"
$proxy="sichas-tunnel-$tag"
try {
    Write-Host 'СЕЙЧАС | Минск. Проверка рабочего сервера на 8082'
    $old=OneContainer 8082
    if ((GetJson 'http://127.0.0.1:8082/api/version').product -eq 'sichas' -and (LabelOf $old 'sichas.launch') -eq 'minsk') {
        $current=RunDocker exec $old printenv PUBLIC_URL
        if ((GetJson "$current/ready").ok) {Write-Host "Уже запущено: $current";return}
        throw 'Текущий адрес не отвечает. Проверьте CloudPub в Docker. Повторное подключение не выполнялось.'
    }
    $image="sichas-minsk:$tag"
    $managed=(LabelOf $old 'sichas.launch') -eq 'standalone-1'
    if ($managed) {
        $root=LabelOf $old 'sichas.original'
        $previous=LabelOf $old 'sichas.proxy'
    } else {
        if ((LabelOf $old 'com.docker.compose.service') -ne 'app') {throw 'На 8082 запущен неизвестный сервис. Остановлено.'}
        $root=LabelOf $old 'com.docker.compose.project.working_dir'
    }
    if ($root -match '^/(?:run/desktop/mnt/host|host_mnt|mnt)/([a-zA-Z])/(.+)$') {
        $root=$Matches[1]+':/'+$Matches[2]
    }
    $cfg=Join-Path $root '.env.pc-telegram'
    if (!(Test-Path -LiteralPath $cfg -PathType Leaf)) {throw 'Не найден исходный файл .env.pc-telegram. Ничего не переключено.'}
    $nets=RunDocker inspect --format '{{json .NetworkSettings.Networks}}' $old | ConvertFrom-Json
    $net=@($nets.PSObject.Properties.Name)
    if ($net.Count -ne 1 -or $net[0] -eq 'bridge') {throw 'Не удалось однозначно определить сеть PostgreSQL.'}
    $network=$net[0]
    $oldUrl=RunDocker exec $old printenv PUBLIC_URL
    $oldUrl=$oldUrl.TrimEnd('/')
    if ($oldUrl -notmatch '^https://[a-z0-9-]+\.trycloudflare\.com$') {throw 'Адрес действующего приложения изменился. Автозамена отменена.'}
    $before=@'
import sys,os,requests,hashlib
try:
    e=os.environ
    assert e.get('BOT_USERNAME')=='vmeste_rjadom_bot'
    def read(method):
        return requests.get('https://api.telegram.org/bot'+e['TELEGRAM_BOT_TOKEN']+'/'+method,timeout=10,allow_redirects=False).json()['result']
    assert read('getMe')['username'].lower()=='vmeste_rjadom_bot'
    root=e['PUBLIC_URL'].rstrip('/')
    assert read('getWebhookInfo')['url']==root+'/telegram/webhook'
    assert read('getChatMenuButton')['web_app']['url'].rstrip('/')==root
    print(hashlib.sha256('|'.join(e[x] for x in ('DATABASE_URL','TELEGRAM_BOT_TOKEN','SELFIE_ENCRYPTION_KEY','SECRET_KEY','ADMIN_TELEGRAM_IDS')).encode()).hexdigest())
except Exception: sys.exit('Telegram or saved configuration mismatch')
'@
    $signature=$before | docker exec -i $old python -B
    if ($LASTEXITCODE -or $signature -notmatch '^[a-f0-9]{64}$') {throw 'Проверка меню и webhook не прошла. Настройки не изменены.'}
    $common=@('--network',$network,'--env-file',$cfg,'-e','APP_ENV=production','-e','ALLOW_TEST_AUTH=false','-e','ENABLE_SSE=false','--read-only','--tmpfs','/tmp','--security-opt','no-new-privileges:true')
    $test=$before + [Environment]::NewLine + "import main; main.verify_production_schema(); assert main.api_version"
    Write-Host 'Собираю образ. Проверка PostgreSQL пройдёт на новой временной базе.'
    RunDocker build -q --target release -t $image . | Out-Null
    $sandbox="sichas-test-$tag"
    $pg="pg-$tag"
    $testPass=[guid]::NewGuid().ToString('N')
    $db="postgresql://postgres:$testPass@$pg/test"
    RunDocker network create --internal $sandbox | Out-Null
    try {
        RunDocker run -d --rm --name $pg --network $sandbox --tmpfs /var/lib/postgresql/data -e "POSTGRES_PASSWORD=$testPass" -e POSTGRES_DB=test postgres:16 | Out-Null
        for ($i=0;$i -lt 45;$i++) {
            Start-Sleep -Seconds 1
            & docker exec $pg pg_isready -h 127.0.0.1 -U postgres -d test | Out-Null
            if ($LASTEXITCODE -eq 0) {break}
        }
        if ($LASTEXITCODE) {throw 'Нет ответа от тестовой PostgreSQL.'}
        $testdir=Join-Path (Get-Location).Path 'tests'
        & docker run --rm --network $sandbox --mount "type=bind,source=$testdir,target=/app/tests,readonly" -e "DATABASE_URL=$db" -e "TEST_POSTGRES_URL=$db" -e ALLOW_DESTRUCTIVE_TEST_DB=true -e ALLOW_TEST_AUTH=true -e SECRET_KEY=temporary-check -e SELFIE_ENCRYPTION_KEY=temporary-photo $image python -m unittest discover -s tests
        if ($LASTEXITCODE) {throw 'Тесты не прошли. Прежняя версия остаётся активной.'}
    } finally {
        & docker stop $pg | Out-Null
        & docker network rm $sandbox | Out-Null
    }
    $check=$test | docker run --rm -i @common -e "PUBLIC_URL=$oldUrl" -e ALEMBIC_RUNNING=1 $image python -B
    if ($LASTEXITCODE -or ($check -join '') -ne $signature) {throw 'База или настройки отличаются. Переключение отменено.'}
    $operator=(Read-Host 'ФИО или название оператора для открытой страницы правил (Enter — отмена)').Trim()
    if (!$operator) {return}
    if ($operator.Length -gt 150 -or $operator -match '[<>"]') {throw 'Проверьте имя оператора.'}
    Write-Host 'Следующий шаг подключит CloudPub к отдельной проверочной странице. Убедитесь, что инспектор трафика в личном кабинете выключен.'
    Write-Host 'Токен CloudPub сохранится в настройках контейнера Docker на этом ПК. Для выхода оставьте поле пустым.'
    $secure=Read-Host 'Токен CloudPub, НЕ токен Telegram' -AsSecureString
    if (!$secure.Length) {return}
    $external="sichas-public-$tag"
    $probe="probe-$tag"
    $nonce=[guid]::NewGuid().ToString('N')
    $probeCode=@'
import http.server,os
class Probe(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(('{"id":"'+os.environ['CHECK_ID']+'"}').encode())
http.server.HTTPServer(('0.0.0.0',8080),Probe).serve_forever()
'@
    RunDocker network create $external | Out-Null
    $stage=$true
    $probeText=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($probeCode))
    RunDocker run -d --name $probe --network $external --network-alias minsk-app -e "CHECK_ID=$nonce" $image python -B -c "import base64;exec(base64.b64decode('$probeText'))" | Out-Null

    $ptr=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $env:TOKEN=[Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr).Trim()
        if ($env:TOKEN -match '^[0-9]+:') {throw 'Похоже на токен Telegram. Передача отменена.'}
        RunDocker run -d --restart unless-stopped --name $proxy --network $external --label "sichas.tunnel=$tag" -v "sichas-cp-${tag}:/home/cloudpub" -e TOKEN -e HTTP=minsk-app:8080 cloudpub/cloudpub:latest run | Out-Null
        $tunnel=$true
    } finally {
        Remove-Item Env:TOKEN -ErrorAction SilentlyContinue
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
        $secure.Dispose()
    }
    $url=''
    for ($i=0;$i -lt 35;$i++) {
        Start-Sleep -Seconds 2
        $log=(& cmd.exe /d /c "docker logs $proxy 2>&1") -join ' '
        $matchesCP=[regex]::Matches($log,'https://[a-zA-Z0-9-]+\.cloudpub\.ru\b')
        if ($matchesCP.Count) {$url=$matchesCP[$matchesCP.Count-1].Value;break}
    }
    if (!$url) {$url=(Read-Host 'Введите адрес https://…cloudpub.ru из раздела Публикации').TrimEnd('/')}
    if ($url -notmatch '^https://[a-zA-Z0-9-]+\.cloudpub\.ru$') {throw 'Не получен адрес CloudPub.'}
    $verified=$false
    for ($i=0;$i -lt 12;$i++) {
        try {
            if ((GetJson "$url/check").id -ceq $nonce) {$verified=$true;break}
        } catch {}
        Start-Sleep -Seconds 2
    }
    if (!$verified) {throw 'Внешняя проверка адреса не пройдена. Бот не переключён.'}
    Write-Host "Проверен $url. Через CloudPub будут передаваться запросы реальных участников. Приложение использует прежнюю PostgreSQL."
    if ((Read-Host 'Переключить меню и webhook @vmeste_rjadom_bot на этот адрес? 1 — да, Enter — отмена') -ne '1') {return}
    RunDocker rm -f $probe | Out-Null
    RunDocker stop $old | Out-Null
    $stopped=$true
    RunDocker run -d --name $name --label 'sichas.launch=minsk' --label "sichas.original=$root" --label "sichas.proxy=$proxy" --restart unless-stopped @common -p '127.0.0.1:8082:8080' -e "PUBLIC_URL=$url" -e "SICHAS_OPERATOR=$operator" $image gunicorn --bind 0.0.0.0:8080 --worker-class gthread --workers 1 --threads 16 --timeout 0 main:app | Out-Null
    $started=$true
    RunDocker network connect --alias minsk-app $external $name | Out-Null
    RunDocker restart $proxy | Out-Null
    $until=(Get-Date).AddSeconds(110)
    do {
        Start-Sleep -Seconds 3
        try {
            $health=GetJson "$url/health"
            if (!$health.ok -or !$health.telegram_bot_configured) {continue}
            if ((GetJson "$url/api/version").product -ne 'sichas' -or !(GetJson "$url/ready").ok) {continue}
            $final=$before | docker exec -i $name python -B
            if (!$LASTEXITCODE -and $final -eq $signature) {$ok=$true;break}
        } catch {continue}
    } while ((Get-Date) -lt $until)
    if (!$ok) {throw 'Не подтверждены HTTPS, сборка или настройки Telegram.'}
    Write-Host 'ГОТОВО. Проверены HTTPS, PostgreSQL, версия, меню и webhook.' -ForegroundColor Green
    Write-Host "Адрес $url"
    Write-Host 'Закройте старое окно приложения и откройте его заново кнопкой бота. Оставьте Docker Desktop включённым.'
    if ($managed -and $previous -match '^sichas-tunnel-[a-f0-9]{10}$') {
        & docker stop $previous | Out-Null
    }
} catch {
    Write-Host ('Остановлено. '+$_.Exception.Message) -ForegroundColor Yellow
} finally {
    if (!$ok) {
        if ($started) {& docker stop $name | Out-Null}
        if ($stopped) {
            & docker start $old | Out-Null
            if ($LASTEXITCODE) {Write-Host 'Не удалось запустить прежний контейнер.'}
            else {Write-Host 'Прежний контейнер запущен. Связь со старым адресом не подтверждена.'}
        }
        if ($tunnel) {& docker rm -f $proxy | Out-Null}
        if ($stage) {
            if ((& docker ps -aq --filter "name=^/$probe$")) {& docker rm -f $probe | Out-Null}
            if ($started) {& docker rm $name | Out-Null}
            & docker network rm $external | Out-Null
        }
    }
}
