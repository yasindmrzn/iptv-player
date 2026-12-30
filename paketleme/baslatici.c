/* KADRAJ.exe - paketteki Python ile uygulamayi baslatan kucuk baslatici */
#include <windows.h>
#include <wchar.h>

static void say(const wchar_t *text) { MessageBoxW(NULL, text, L"KADRAJ", MB_OK | MB_ICONINFORMATION); }

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR a, int show) {
    static wchar_t dir[4096], py[4400], script[4400], cmd[9000];
    DWORD n = GetModuleFileNameW(NULL, dir, 4096);
    if (n == 0 || n >= 4096) { say(L"Klas\u00f6r yolu \u00e7ok uzun. KADRAJ klas\u00f6r\u00fcn\u00fc C:\\KADRAJ konumuna ta\u015f\u0131y\u0131n."); return 1; }
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;
    swprintf(py, 4400, L"%ls\\sistem\\python\\pythonw.exe", dir);
    swprintf(script, 4400, L"%ls\\sistem\\uygulama\\main.py", dir);
    if (GetFileAttributesW(py) == INVALID_FILE_ATTRIBUTES || GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        say(L"Program dosyalar\u0131 bulunamad\u0131.\n\n"
            L"Zip dosyas\u0131n\u0131 a\u00e7madan \u00e7al\u0131\u015ft\u0131rm\u0131\u015f olabilirsiniz. \u0130ndirdi\u011finiz zip dosyas\u0131na sa\u011f t\u0131klay\u0131n, "
            L"\"T\u00fcm\u00fcn\u00fc ay\u0131kla\" se\u00e7in ve a\u00e7\u0131lan klas\u00f6rdeki KADRAJ.exe'ye \u00e7ift t\u0131klay\u0131n.");
        return 1;
    }
    swprintf(cmd, 9000, L"\"%ls\" -E -s -X utf8 \"%ls\"", py, script);
    STARTUPINFOW si = { sizeof si };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(py, cmd, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi)) {
        wchar_t msg[300];
        swprintf(msg, 300, L"Program ba\u015flat\u0131lamad\u0131 (Windows hata kodu %lu).\n\nAntivir\u00fcs program\u0131 engellemi\u015f olabilir.", GetLastError());
        say(msg);
        return 1;
    }
    DWORD code = 0;
    if (WaitForSingleObject(pi.hProcess, 8000) == WAIT_OBJECT_0 && GetExitCodeProcess(pi.hProcess, &code) && code != 0)
        say(L"Program a\u00e7\u0131l\u0131rken bir hata oldu.\n\nAyr\u0131nt\u0131 \u015fu dosyada: %APPDATA%\\Kadraj\\kadraj.log");
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)code;
}
