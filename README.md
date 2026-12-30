# KADRAJ

Windows 10/11 için libmpv tabanlı IPTV oynatıcı. Xtream Codes ve M3U/M3U8 destekler.
Uygulama yayın içermez; kendi hesabınızla kullanılır.

## İndir ve kur

1. [KADRAJ-Kurulum.exe](https://github.com/yasindmrzn/iptv-player/releases/download/kadraj-v1.0.0/KADRAJ-Kurulum.exe) dosyasını indirin.
2. Çift tıklayın. Windows "Kişisel bilgisayarınızı korudu" derse **Ek bilgi → Yine de çalıştır**.
3. Kurulum bitince program açılır; masaüstüne de simgesi eklenir.

## Geliştirme

```
pip install -r requirements.txt
python main.py                # yanına libmpv-2.dll ve vulkan-1.dll koyun
python tests/smoke.py         # uçtan uca deneme
```

`kadraj` dalına yapılan her gönderimde GitHub Actions uygulamayı Windows'ta dener ve kurulum dosyasını derler.
`api_client.py` içindeki `APP_VERSION` artırılmışsa dosya yeni bir `kadraj-v<sürüm>` olarak yayınlanır;
yayınlanmış bir sürümün üzerine yazılmaz. 1.0.0, Windows gerektirmeyen `paketleme/tasinabilir.py` ile hazırlandı.

Bu dal, aynı depodaki PashaPlayer'dan bağımsızdır.

## Lisans

GPL-3.0. PyQt6 (GPL v3) ve libmpv/FFmpeg (GPL) içerir; kurulum paketindeki Vulkan yükleyicisi Apache-2.0'dır.
