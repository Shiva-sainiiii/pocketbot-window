[Setup]
AppName=Momo
AppVersion=1.0
DefaultDirName={autopf}\Momo
PrivilegesRequired=lowest
OutputDir=out
OutputBaseFilename=MomoSetup
Compression=lzma2
SolidCompression=yes
[Files]
Source: "dist\Momo\*"; DestDir: "{app}"; Flags: recursesubdirs
[Icons]
Name: "{autoprograms}\Momo"; Filename: "{app}\Momo.exe"
Name: "{autodesktop}\Momo"; Filename: "{app}\Momo.exe"
[Run]
Filename: "{app}\Momo.exe"; Description: "Momo chalao"; Flags: postinstall nowait skipifsilent
