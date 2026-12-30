; KADRAJ kurulum sihirbazı (Inno Setup 6)
; Yönetici izni istemez; yalnızca oturum açan kullanıcıya kurar.
#ifndef Surum
  #define Surum "1.0.0"
#endif
; KADRAJ.exe'nin bulunduğu hazır klasör
#ifndef Kaynak
  #define Kaynak "..\dist\KADRAJ"
#endif

[Setup]
AppId={{6F0B3C52-7E0E-4C0B-9C2E-5D3B1A8E4F77}
AppName=KADRAJ
AppVersion={#Surum}
AppVerName=KADRAJ {#Surum}
AppPublisher=KADRAJ
VersionInfoVersion={#Surum}
DefaultDirName={localappdata}\Programs\KADRAJ
PrivilegesRequired=lowest
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\cikti
OutputBaseFilename=KADRAJ-Kurulum
SetupIconFile=kadraj.ico
UninstallDisplayIcon={app}\KADRAJ.exe
UninstallDisplayName=KADRAJ
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no

[Languages]
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\sistem"

[Files]
Source: "{#Kaynak}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[UninstallDelete]
; Python'un çalışırken ürettiği önbellek dosyaları
Type: filesandordirs; Name: "{app}\sistem"

[Icons]
Name: "{autodesktop}\KADRAJ"; Filename: "{app}\KADRAJ.exe"
Name: "{autoprograms}\KADRAJ"; Filename: "{app}\KADRAJ.exe"

[Run]
Filename: "{app}\KADRAJ.exe"; Description: "KADRAJ'ı şimdi aç"; Flags: postinstall nowait skipifsilent
