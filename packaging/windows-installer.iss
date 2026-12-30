[Setup]
AppId={{4852E8AC-940D-461C-8169-EFE30E18D199}
AppName=Image Mody
AppVersion=1.0.8
AppPublisher=Image Mody
AppPublisherURL=https://github.com/lgyEthan/image-mody
AppUpdatesURL=https://github.com/lgyEthan/image-mody/releases/latest
DefaultDirName={localappdata}\Programs\Image Mody
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\Image Mody.exe
PrivilegesRequired=lowest
MinVersion=10.0
SetupArchitecture=x64
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
OutputBaseFilename=Image-Mody-v1.0.8-Windows-x64-Setup
VersionInfoVersion=1.0.8
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Image Mody"; Filename: "{app}\Image Mody.exe"; WorkingDir: "{app}"
