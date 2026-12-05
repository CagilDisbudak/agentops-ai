<div align="center">

# AgentOps

**Yapay zekâ destekli olay (incident) tespiti, analizi ve çözümü — son karar her zaman insanda.**

[English](README.md) · [Türkçe](README.tr.md)

![AgentOps paneli](docs/images/readme/overview.png)

</div>

AgentOps bir mikroservis filosunu izler, bir şey bozulduğunda bunu fark eder ve bir yapay zekâ ajanına *nedenini*
araştırtır. Ajan bir çözüm önerir, bir insanın onaylamasını bekler, düzeltmeyi güvenli şekilde uygular ve servisin
gerçekten toparlandığını doğrular. Her şey tek komutla yerelde çalışır. Hiçbir model gerektirmeyen, deterministik bir
mock LLM ile tamamen çevrimdışı çalışabilir; isterseniz OpenAI, LM Studio veya Ollama da kullanılabilir.

> **Durum:** Sekiz aşamanın tamamı bitti: backend, yapay zekâ ajanı, RAG, MCP, onaylar, bildirimler, panel,
> Kubernetes, güvenlik incelemesi ve testler. Uçtan uca döngü hem Docker Compose'da hem Kubernetes'te (kind)
> doğrulandı. Bkz. [TASKS.md](TASKS.md).

## İçindekiler

- [Ne yapar?](#ne-yapar)
- [Panel turu](#panel-turu)
- [Hızlı başlangıç](#hızlı-başlangıç)
- [Adım adım: arızadan çözülmüş olaya](#adım-adım-arızadan-çözülmüş-olaya)
- [Mimari](#mimari)
- [Kubernetes'te çalıştırmak](#kuberneteste-çalıştırmak)
- [Grafana ile izleme](#grafana-ile-izleme)
- [Tasarımdan gelen güvenlik](#tasarımdan-gelen-güvenlik)
- [Gerçek bir LLM kullanmak](#gerçek-bir-llm-kullanmak)
- [Bir MCP istemcisi bağlamak](#bir-mcp-istemcisi-bağlamak)
- [Yerel geliştirme ve testler](#yerel-geliştirme-ve-testler)
- [Yapılandırma](#yapılandırma)
- [Yol haritası](#yol-haritası) · [Katkı](CONTRIBUTING.md) · [Güvenlik](SECURITY.md) · [Lisans](#lisans)

## Ne yapar?

```mermaid
flowchart LR
    A[Bir serviste arıza] --> B[Loglar ve metrikler<br/>toplanır]
    B --> C[Tespit kuralı tetiklenir<br/>olay açılır]
    C --> D[Yapay zekâ ajanı araştırır<br/>loglar · metrikler · geçmiş · runbook'lar]
    D --> E[Kök neden analizi<br/>+ çözüm önerisi]
    E --> F{İnsan onayı}
    F -- onaylandı --> G[Aksiyon MCP<br/>üzerinden uygulanır]
    G --> H[Toparlanma doğrulanır]
    H --> I[Olay çözülür<br/>rapor oluşturulur]
    F -- reddedildi --> J[Nöbetçi ekibe<br/>devredilir]
```

| Yetenek | Kısaca |
|---|---|
| **Gözlemlenebilirlik** | Kafka üzerinden yapılandırılmış JSON loglar, tam metin log araması ve canlı akış. Sağlık kontrolleri ve Prometheus metrikleri (CPU, bellek, p95 gecikme, istek ve hata oranı, consumer lag). Servis bağımlılık grafiği. |
| **Olay tespiti** | Düzenlenebilir sekiz kural: 5xx oranı, erişilemezlik, veritabanı hataları, CPU, bellek, gecikme, consumer lag ve tekrarlayan exception'lar. Tekrarları birleştirme, bağımlılığa duyarlı korelasyon, eskalasyon, doğrulanan bir yaşam döngüsü, zaman çizelgesi ve kanıtlar. MTTD ve MTTR istatistikleri. |
| **Yapay zekâ analizi** | LangGraph tabanlı ajan araçlarla kanıt toplar. RAG ile (Qdrant) runbook'ları ve geçmiş olayları bulur, hipotezler kurar ve güvenini değerlendirir. Sonuç yapılandırılmış bir kök neden analizidir: birincil ve alternatif açıklamalar, güven oranı, atıf yapılan kanıtlar, sonraki adımlar. Ajan yalnızca gerçekten topladığı kanıtlara atıf yapabilir. |
| **İnsan onaylı düzeltme** | Ajan önerdiği her aksiyon için onay ister ve bekler. Onay gelince aksiyonu MCP sunucusu üzerinden uygular, ardından yeni ve sağlıklı bir metrik ölçümü bekler. Sonuca göre olayı çözer ya da başarısız olarak işaretler. Onaylar tek kullanımlıktır ve parametreleri birebir eşleşmek zorundadır. |
| **MCP sunucusu** | Streamable HTTP ve stdio (resmi SDK) üzerinden 13 araç. Okuma/yazma kapsamları ve onay denetimi var. Docker ve Kubernetes çalışma zamanı adaptörleri ile GitHub entegrasyonu içerir. Her çağrı için bir denetim kaydı tutar. |
| **Raporlar ve bildirimler** | Yalnızca kayıtlı gerçeklerden oluşturulan, sürümlü olay raporları (Markdown ve PDF). Uygulama içi bildirimler, HMAC imzalı webhook'lar, Slack ve e-posta; teslimatlar kalıcı bir yeniden deneme kuyruğundan geçer. |
| **Panel** | Yukarıdakilerin hepsi için gerçek zamanlı React paneli. Her sayı API'den gelir; arayüz kullanıcının yetkilerine göre şekillenir. |
| **Platform** | 10 Python mikroservisi, Kafka, PostgreSQL, Redis, Qdrant, Prometheus ve Grafana. JWT + yenileme token'ları, RBAC, denetim kaydı. Tek bir `docker compose up` ile ayağa kalkar. |

## Panel turu

### Genel bakış
Üst kısımdaki göstergeler şunları gösterir: aktif olaylar, sağlıklı ve arızalı servisler, MTTD, MTTR, hata oranı, gecikme,
ajan çalıştırmaları ve LLM token kullanımı. Altında servis bazında hata oranları, log hacmi, token tüketimi ve bağımlılık
grafiği yer alır. Hepsi WebSocket üzerinden canlı güncellenir. Zil simgesi olaylar, onaylar ve düzeltmelerle ilgili
uygulama içi bildirimleri toplar.

![Bildirimlerle genel bakış](docs/images/readme/overview-notifications.png)

### Servisler ve arıza simülasyonu
Her servis için sağlık durumu, durumun nedeni ve metrik grafikleri ile bağımlılık grafiği bu sayfadadır. Arıza paneli
gerçek arızalar oluşturur: veritabanı kesintisi, HTTP 500'ler, gecikme, çökme, CPU doygunluğu, takılan Kafka consumer'ı.

![Servisler](docs/images/readme/services.png)

### Canlı log gezgini
Metin, servis ve seviyeye göre arama yapabilir, sonuçlarda imleç tabanlı sayfalama ile gezinebilirsiniz. Bu sırada yeni
satırlar alındıkları anda akar. Bir satıra tıklayınca trace id, stack trace ve yapılandırılmış alanlar açılır.

![Canlı loglar](docs/images/readme/logs.png)

### Olaylar ve yapay zekâ analizi
Kök neden analizi bu ekranda görünür: güven oranı, birincil hipotez, alternatif açıklamalar, atıf yapılan kanıtlar ve
önerilen düzeltme. Olay zaman çizelgesi her sinyali, kararı ve aksiyonu kaydeder.

<p>
  <img src="docs/images/readme/incident-analysis.png" alt="Yapay zekâ kök neden analizi" width="49%">
  <img src="docs/images/readme/incident-timeline.png" alt="Olay zaman çizelgesi" width="49%">
</p>

### Onay merkezi
Çalışan bir sistemi değiştiren hiçbir şey burada bir karar verilmeden gerçekleşmez. Her istekte aksiyon ve birebir
parametreleri, ajanın gerekçesi, beklenen etki, risk ve destekleyici kanıtlar görünür. Onaylama ve reddetme de bu
ekrandan yapılır.

<p>
  <img src="docs/images/readme/approvals.png" alt="Onay merkezi" width="49%">
  <img src="docs/images/readme/approve-dialog.png" alt="Onay penceresi" width="49%">
</p>

### Ajan çalıştırma zaman çizelgesi
Her araştırma adım adım izlenebilir: graf düğümleri, MCP üzerinden araç çağrıları ve LLM çağrıları; girdileri,
çıktıları, süreleri ve token sayılarıyla birlikte. Çizelge onay için verilen aradan sonra kaldığı yerden devam eder ve
uygulama ile doğrulama sonucunu da gösterir.

![Ajan çalıştırma zaman çizelgesi](docs/images/readme/agent-run.png)

### Olay raporları
Her çözümde yalnızca kayıtlı gerçeklerden üretilir. İçinde yönetici özeti, zaman çizelgesi, kök neden, kanıtlar,
düzeltme, sonuç ve önleyici öneriler bulunur. Markdown veya PDF olarak indirilebilir.

![Olay raporu](docs/images/readme/report.png)

### Bilgi bankası, MCP araçları, denetim ve ayarlar
Bilgi bankasına runbook, PDF ve depo dokümanları yükleyip indeksleyebilir, kaynak gösteren yanıtlarla soru
sorabilirsiniz. MCP araç kayıt defterinde her aracı ve her araç çağrısını inceleyebilirsiniz. Denetim kaydında arama
yapılabilir; ayarlardan tespit kuralları, bildirim kanalları ve kullanıcılar yönetilir.

<p>
  <img src="docs/images/readme/knowledge.png" alt="Bilgi bankası" width="49%">
  <img src="docs/images/readme/mcp.png" alt="MCP araç kayıt defteri" width="49%">
</p>
<p>
  <img src="docs/images/readme/audit.png" alt="Denetim kaydı" width="49%">
  <img src="docs/images/readme/rules.png" alt="Tespit kuralları" width="49%">
</p>

### Mobilde de çalışır
Arayüz telefon genişliğine kadar uyum sağlar. Nöbetçi mühendis inceleme ve onayı her yerden yapabilir.

<p align="center"><img src="docs/images/readme/mobile.png" alt="Telefonda onay merkezi" width="300"></p>

## Hızlı başlangıç

**Gereksinimler:** Docker Desktop (veya Docker Engine) ve Compose v2.24+. Docker'a yaklaşık 8 GB bellek ayrılmalıdır.

```bash
git clone https://github.com/CagilDisbudak/agentops-ai.git
cd agentops-ai
docker compose up --build -d
```

İlk derleme birkaç dakika sürer. Hazır olduğunda `docker compose ps` her servisi `healthy` olarak gösterir. Yerel
kullanım için `.env` dosyası gerekmez. Bir ayarı değiştirmek isterseniz `.env.example` dosyasını `.env` olarak kopyalayın.

> macOS'ta Docker Desktop kurduktan sonra `docker` komutu bulunamıyorsa `~/.docker/bin` dizinini `PATH`'e ekleyin.
> Alternatif olarak Docker Desktop'ta *Settings → Advanced → System* seçeneğini etkinleştirin.

| Adres | Ne |
|---|---|
| **http://localhost:3000** | **Panel** |
| http://localhost:8000/docs | API gateway (OpenAPI) |
| http://localhost:3001 | Grafana (`admin` / `agentops`) |
| http://localhost:9090 | Prometheus |

Demo hesapları aşağıdadır. Bunlar `docker-compose.yml` içindeki geliştirme varsayılanlarıdır; **yerel kullanım dışında
mutlaka değiştirin**.

| Rol | E-posta | Şifre | Yetki |
|---|---|---|---|
| Admin | `admin@agentops.local` | `Admin!Pass2026` | her şey: denetim kaydı, kurallar, kanallar ve kullanıcılar dahil |
| Engineer | `engineer@agentops.local` | `Engineer!Pass2026` | aksiyon onaylama, ajanı çalıştırma, arıza oluşturma, olay ve doküman yönetimi |
| Viewer | `viewer@agentops.local` | `Viewer!Pass2026` | yalnızca okuma |

Durdurmak için `docker compose down` kullanın. Veri volume'larını da silmek isterseniz komuta `-v` ekleyin.

## Adım adım: arızadan çözülmüş olaya

1. **Giriş yapın:** http://localhost:3000 adresinde engineer veya admin hesabıyla oturum açın. Trafik üreteci arka planda
   zaten sipariş veriyor.
2. **Bir şeyi bozun:** *Services* → *Fault simulation* → `payment-service` üzerinde **Inject** → *Database connection
   failures*. Servis artık gerçekten hata verir: veritabanı sürücüsü "connection refused" alır.
3. **Tespiti izleyin:** Birkaç saniye içinde servis *degraded* olur ve hata logları *Live logs* sayfasına akmaya başlar.
   *Incidents* altında, hatalı log satırlarını kanıt olarak içeren bir olay belirir.
4. **Yapay zekâ analizini okuyun:** Ajan otomatik başlar. Olayı açtığınızda kök neden analizi sorunu
   `payment-service`'in veritabanı bağlantısı olarak belirtir. Güven oranını, alternatif açıklamaları ve kanıtları da
   gösterir ve yeniden başlatma önerir.
5. **Karar verin:** Olay *Awaiting approval* durumundadır. *Approval center*'da gerekçeyi, etkiyi ve riski inceleyip
   **Approve**'a basın.
6. **Düzeldiğini görün:** Ajan konteyneri MCP sunucusu üzerinden yeniden başlatır. Ardından yeniden başlatmadan daha yeni,
   sağlıklı bir metrik ölçümü bekler ve olayı çözer. Olay raporu *Report* sekmesindedir (Markdown/PDF). Bildirimleri zil
   simgesinde, ajanın attığı her adımı ise *Agent runs* sayfasında görebilirsiniz.

Aynı akış API ile de yapılabilir:

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"engineer@agentops.local","password":"Engineer!Pass2026"}' | jq -r .access_token)
curl -s -X POST http://localhost:8000/api/v1/demo/payment-service/faults -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"type":"db_failure"}'
curl -s "http://localhost:8000/api/v1/approvals?status=pending" -H "Authorization: Bearer $TOKEN" | jq '.items[0]'
```

Diğer arıza türleri: `http_500`, `latency`, `crash`, `cpu_overload` ve `kafka_consumer_failure` (yalnızca inventory).

## Mimari

```mermaid
flowchart LR
    ui[Panel<br/>React · nginx] -->|REST + WebSocket| gw[API Gateway]
    gw --> auth[Auth]
    gw --> logs[Log toplama]
    gw --> met[Metrik toplama]
    gw --> inc[Olay yönetimi<br/>onaylar · raporlar]
    gw --> agent[Yapay zekâ ajanı<br/>LangGraph]
    gw --> rag[RAG<br/>bilgi bankası]
    gw --> mcp[MCP sunucusu]
    gw --> notif[Bildirimler]
    gw -->|arıza oluşturma| demo[Demo servisleri<br/>user · order · payment · inventory]
    agent -->|MCP üzerinden araçlar| mcp
    mcp --> logs & met & inc & rag
    mcp -->|onaylı yeniden başlatmalar| proxy[Docker socket proxy]
    proxy --> demo
    demo -->|loglar · siparişler| kf[(Kafka)]
    kf --> logs & inc & agent & rag & notif & gw
    rag --> qd[(Qdrant)]
    auth & logs & met & inc & agent & rag & notif --> pg[(PostgreSQL)]
    met -->|PromQL| prom[(Prometheus)]
    prom --> graf[Grafana]
```

Her servis kendi PostgreSQL şemasına sahiptir. Servisler birbirleriyle REST (servis token'larıyla) ve sürümlü Kafka
olayları üzerinden konuşur. Tasarımın ayrıntıları [ARCHITECTURE.md](ARCHITECTURE.md) dosyasındadır: servis sınırları,
uçtan uca akış, ajan iş akışı, güvenlik modeli ve mimari kararlar. Sözleşmeler: [HTTP API](docs/api.md) ·
[Kafka olayları](docs/events.md) · [veritabanı](docs/database.md) · [frontend](docs/frontend.md).

## Kubernetes'te çalıştırmak

Kustomize manifestleri aynı platformu herhangi bir kümeye kurar:
- veritabanları için kalıcı diskli StatefulSet'ler;
- probe'ları ve kaynak limitleri tanımlı Deployment'lar;
- Ingress, RBAC ve varsayılanı "tümünü reddet" olan ağ politikaları.

Her pod `restricted` Pod Security profilini karşılar. MCP sunucusunun Kubernetes rolü yalnızca dört demo
deployment'ını, adlarıyla belirtilmiş olarak, yeniden başlatabilir veya ölçekleyebilir.

```bash
make k8s-up                       # kind kümesi + imajlar + imza anahtarları + kubectl apply -k k8s/local
kubectl -n agentops get pods -w
kubectl -n agentops port-forward svc/dashboard 3000:8080
```

Kubernetes'te ajanın yeniden başlatmaları, Kubernetes API üzerinden yapılan rollout restart'lara dönüşür.
`k8s/production` gerçek bir küme için şablondur: kendi registry'niz, git'e girmeyen bir sır dosyası, TLS'li alan
adı ve production modu. Ayrıntılar: [k8s/README.md](k8s/README.md).

## Grafana ile izleme

http://localhost:3001 adresinde (`admin` / `agentops`) iki pano hazır gelir:
- **AgentOps Platform:** trafik, gecikme, hatalar, CPU, bellek, Kafka ve aktif arızalar.
- **AgentOps Incidents & AI Agent:** sonuçlarına göre tespit sinyalleri, olaylar, ajan çalıştırmaları ve süreleri,
  LLM token'ları, onaylar, MCP araç çağrıları ve gecikmeleri, bildirimler.

![Grafana: olaylar ve yapay zekâ ajanı](docs/images/readme/grafana-incidents-ai.png)

## Tasarımdan gelen güvenlik

- **Kısıtsız komut çalıştırma yoktur.** Modele yalnızca salt okunur araçlar verilir. Sistemi değiştiren aksiyonları kod
  çalıştırır ve şu koşulların hepsi sağlanmalıdır:
  - aksiyon yalnızca MCP sunucusu üzerinden çalışır;
  - hedef, izin listesindeki bir demo servisi olmalıdır;
  - onaylanmış, süresi dolmamış ve kullanılmamış bir onay gerekir;
  - onaydaki aksiyon ve parametreler istekle birebir eşleşmelidir.

  Hiçbir yerde shell veya exec yolu yoktur.
- **Onaylarda katmanlı savunma.** Onayı ajan ister; MCP sunucusu ise çalıştırma anında onayı yeniden kontrol eder. Olay
  servisi onayı atomik olarak talep eder; böylece onay, eşzamanlı çağrılarda bile yalnızca bir kez kullanılabilir.
- **Uydurma yoktur.** Kanıtlar toplandıkları anda sabit kimlikler alır; başka bir şeye atıf yapan analiz reddedilir.
  Raporlar yalnızca kayıtlı gerçeklerden oluşturulur. Doğrulama için aksiyondan sonra alınmış, gerçek ve sağlıklı bir
  metrik ölçümü gerekir.
- **Güvenilmeyen girdi.** Loglar, dokümanlar ve olay metinleri modele ulaşmadan önce şu işlemlerden geçer:
  - normalize edilir (gizli Unicode karakterleri temizlenir);
  - içeriğin kendisinin kapatamayacağı bloklarla sınırlandırılır;
  - prompt injection kalıpları için işaretlenir;
  - boyutları kısıtlanır.

  Yetkiler prompt'ta değil, kodda uygulanır. Ayrı bir test paketi (`make test-security`) şunu doğrular: her enjekte
  talimata uyan bir model bile ajanın yapabileceklerini genişletemez.
- **En az yetki.** Token'lar RS256 ile imzalanır ve özel anahtar yalnızca auth-service'tedir. Böylece başka hiçbir
  servis, özellikle de bozulabilen demo servisleri, token üretemez. Demo servisleri yalnızca kendi şemasına erişebilen
  bir veritabanı kullanıcısıyla bağlanır. Docker erişimi, özel bir ağdaki socket proxy üzerinden ve yalnızca
  listeleme, log okuma ve yeniden başlatma için verilir. `mcp:write` yalnızca servislere verilen bir kapsamdır. RBAC
  her serviste yeniden kontrol edilir.
- **Güvenli varsayılanlar.** `ENVIRONMENT=production` ile servisler, herkese açık bir geliştirme sırrı veya yer
  tutucu değerle başlamayı reddeder. Tehdit modeli ve sıkılaştırma listesi [SECURITY.md](SECURITY.md) dosyasındadır.
- **Hesaplar ve denetim.** Hesap güvenliği:
  - Argon2id parola özetleme;
  - 15 dakikalık JWT'ler;
  - yeniden kullanım tespiti olan, dönen yenileme token'ları;
  - hesap kilitleme ve hız sınırları.

  Her giriş, erişim reddi, onay, araç çağrısı ve düzeltme gerçek istemci IP'siyle denetim kaydına yazılır.

## Gerçek bir LLM kullanmak

Varsayılan `mock` sağlayıcı model gerektirmez ve tekrarlanabilir sonuçlar verir. Gerçek bir model için `.env` dosyasına
şunları yazın:

```bash
# OpenAI
LLM_PROVIDER=openai_compatible
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini

# LM Studio (araç çağırabilen bir model yükleyip sunucusunu başlatın)
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://host.docker.internal:1234/v1
LLM_MODEL=qwen2.5-7b-instruct
LLM_STRUCTURED_METHOD=json_schema

# Ollama
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://host.docker.internal:11434/v1
LLM_MODEL=llama3.1:8b
```

Ardından `docker compose up -d agent-service rag-service` komutunu çalıştırın ve bağlantıyı *Settings → AI provider →
Test connection* ile sınayın.

Yöneticiler ajanın sağlayıcısını çalışma anında da değiştirebilir: *Settings → AI provider → Change provider*.
Aday ayar kaydetmeden önce test edilebilir; ortam ayarlarına tek tıkla geri dönülebilir. Değişiklik yeniden
başlatma gerektirmeden bir sonraki LLM çağrısında geçerli olur ve tüm ajan replikalarına ulaşır.

API anahtarı:
- şifreli saklanır ve bir daha gösterilmez;
- girildiği sunucudan başka bir sunucuya asla gönderilmez.

Aynı güvenlik önlemleri her sağlayıcı için geçerlidir.

![LLM sağlayıcısını çalışma anında değiştirmek](docs/images/readme/provider-dialog.png)

## Bir MCP istemcisi bağlamak

Harici MCP istemcileri (IDE'ler, masaüstü asistanları, ajanlar) gateway uç noktasını bir bearer token ile kullanır. Kullanıcı token'ı
okuma araçlarına erişim verir. Yazma araçları için `mcp:write` kapsamına sahip bir servis istemcisi gerekir; sistemi
değiştiren araçlar ayrıca onaylanmış bir `approval_id` ister.

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"engineer@agentops.local","password":"Engineer!Pass2026"}' | jq -r .access_token)
curl -s -X POST http://localhost:8000/api/v1/mcp -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

stdio için ortamda `SERVICE_CLIENT_ID`, `SERVICE_CLIENT_SECRET`, `AUTH_SERVICE_URL` ve servis adresleri tanımlıyken
`uv --directory backend run python -m agentops.mcp --stdio` komutunu çalıştırın.

## Yerel geliştirme ve testler

Gereksinimler: [uv](https://docs.astral.sh/uv/) (Python 3.12'yi kendisi kurar) ve Node.js 22+.

```bash
make install            # backend bağımlılıkları (tüm servis ekstraları)
make check              # ruff + mypy --strict + pytest
make test-security      # prompt injection direnç paketi
make coverage           # kapsama raporu, %85'in altında başarısız olur
make up-infra           # Docker'da yalnızca Postgres, Redis, Kafka, Qdrant, Prometheus, Grafana
make migrate            # alembic upgrade head (DATABASE_URL)
make run-gateway        # ayrıca run-auth, run-logs, run-metrics, run-incidents, run-agent, run-rag, run-mcp, run-notifications
make fe-install && make fe-dev   # :5173'te panel; /api ve /ws isteklerini :8000'deki gateway'e yönlendirir
make fe-check           # panelin tip kontrolü + testleri
```

Backend test paketi yaklaşık 450 test içerir (%91 satır kapsaması) ve altyapı gerektirmez: SQLite, fakeredis ve bellek içi bir olay veri
yolu kullanır. Aynı testler `TEST_DATABASE_URL` / `TEST_REDIS_URL` ile hiç değişmeden gerçek PostgreSQL ve Redis'e karşı
da çalışır. Paket uçtan uca testler de içerir: bu testler bir arızayı tespit, analiz, onay, düzeltme ve çözüm
aşamalarından süreç içinde geçirir. Panelin ayrıca kendi Vitest + Testing Library test paketi vardır.

## Yapılandırma

Tüm servisler ortam değişkenlerini okur. Değiştirmeniz muhtemel olanlar [.env.example](.env.example) dosyasında
açıklanmıştır.

| Değişken | Varsayılan | Amaç |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` değerinde geliştirme sırları, HS256 token'lar ve joker CORS reddedilir |
| `JWT_PRIVATE_KEY_FILE` / `JWT_PUBLIC_KEY_FILE` | üretilir | RS256 imza anahtarı (yalnızca auth-service) / doğrulama anahtarı (her servis); Compose ilk açılışta üretir |
| `POSTGRES_PASSWORD` / `DEMO_DATABASE_PASSWORD` | geliştirme değerleri | platform veritabanı kullanıcısı / demo servislerinin kullanıcısı (yalnızca demo şeması) |
| `DEMO_ADMIN_PASSWORD` / `DEMO_ENGINEER_PASSWORD` / `DEMO_VIEWER_PASSWORD` | geliştirme değerleri | demo hesap şifreleri |
| `LLM_PROVIDER` / `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | `mock` | yapay zekâ sağlayıcısı (yukarıya bakın) |
| `SETTINGS_ENCRYPTION_KEY` / `LLM_ALLOWED_HOSTS` | — | panelden girilen API anahtarlarını şifreler / sağlayıcı adreslerini kısıtlar |
| `AGENT_AUTO_INVESTIGATE` / `AGENT_AUTO_INVESTIGATE_MIN_SEVERITY` | `true` / `medium` | otomatik analizler |
| `AGENT_REQUEST_APPROVALS` | `true` | onay iste ve düzelt (`false`: yalnızca analiz) |
| `AGENT_VERIFY_TIMEOUT_SECONDS` | `180` | aksiyondan sonra toparlanmanın ne kadar bekleneceği |
| `APPROVAL_TTL_SECONDS` | `1800` | bir onayın ne kadar süre geçerli kalacağı |
| `EMBEDDING_PROVIDER` | `hash` | `hash` (çevrimdışı) veya `openai_compatible` embedding'ler |
| `GITHUB_TOKEN` / `GITHUB_REPOSITORIES` | — | GitHub doküman içe aktarımı, commit'ler ve (onaylı) issue'lar; token varsa yalnızca listedeki depolar |
| `SETTLE_SECONDS` | `120` | çözümden sonra ilişkili servislerdeki hata oranı/gecikme kuyrukları yeni olay açmaz |
| `SMTP_HOST` … / `SLACK_WEBHOOK_URL` / `NOTIFY_WEBHOOK_SECRET` | — | bildirim kanalları |
| `DASHBOARD_PORT` / `GATEWAY_PORT` | `3000` / `8000` | host portları |

Servis bazındaki tam liste [docs/api.md](docs/api.md) ve [ARCHITECTURE.md](ARCHITECTURE.md) dosyalarında ve
`backend/src/agentops/` altındaki her servisin `config.py` dosyasındadır.

## Yol haritası

| Aşama | Kapsam | Durum |
|---|---|---|
| 1 | Altyapı ve çekirdek backend | ✅ Tamamlandı |
| 2 | Gözlemlenebilirlik ve demo mikroservisleri | ✅ Tamamlandı |
| 3 | Olay tespiti | ✅ Tamamlandı |
| 4 | Yapay zekâ ajanı ve RAG | ✅ Tamamlandı |
| 5 | MCP entegrasyonu | ✅ Tamamlandı |
| 6 | İnsan onayı ve düzeltme | ✅ Tamamlandı |
| 7 | Frontend paneli | ✅ Tamamlandı |
| 8 | Testler, güvenlik incelemesi, Kubernetes, Grafana, çalışma zamanında LLM ayarları, dokümantasyon | ✅ Tamamlandı |

Sonraki fikirler: hazır kurulumda Kafka SASL/ACL ve Redis ACL, bir Helm chart ve CI iş akışının GitHub'a gönderilmesi.

## Lisans

[MIT](LICENSE)
