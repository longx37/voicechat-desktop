#ifndef AppGuid
  #define AppGuid "56E9CA35-56A9-42AB-9C3F-2CC6D540BD7F"
#endif
#ifndef ProductName
  #define ProductName "VoiceChat"
#endif

[Setup]
AppId={{{#AppGuid}}
AppName={#ProductName}
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\VoiceChat
DefaultGroupName={#ProductName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputFolder}
OutputBaseFilename=VoiceChat-Setup
SetupIconFile={#BundleDir}\_internal\assets\voicechat.ico
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\VoiceChat.exe
RestartApplications=no
CloseApplications=yes
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\VoiceChat"; Filename: "{app}\VoiceChat.exe"; WorkingDir: "{app}"; IconFilename: "{code:LauncherIcon}"; AppUserModelID: "VoiceChat.Desktop"

[Run]
Filename: "{app}\VoiceChat.exe"; WorkingDir: "{app}"; Description: "Launch VoiceChat"; Flags: nowait postinstall skipifsilent
Filename: "{app}\VoiceChat.exe"; WorkingDir: "{app}"; Flags: nowait skipifnotsilent; Check: IsVoiceChatUpdate

[Code]
var
  UpdatePID: Integer;

function LauncherIcon(Param: String): String;
var
  ProfileFolder: String;
begin
  ProfileFolder := GetEnv('VOICECHAT_PROFILE_DIR');
  if ProfileFolder = '' then
    ProfileFolder := ExpandConstant('{localappdata}\VoiceChat');
  Result := AddBackslash(ProfileFolder) + 'data\assets\launcher.ico';
  if not FileExists(Result) then
    Result := ExpandConstant('{app}\VoiceChat.exe');
end;

function OpenProcess(DesiredAccess: Cardinal; InheritHandle: Boolean; ProcessId: Cardinal): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Milliseconds: Cardinal): Cardinal;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function IsVoiceChatUpdate(): Boolean;
begin
  Result := UpdatePID > 0;
end;

function InitializeSetup(): Boolean;
var
  I: Integer;
  Arg: String;
  Process: THandle;
begin
  Result := True;
  for I := 1 to ParamCount do
  begin
    Arg := ParamStr(I);
    if Pos('/voicechatupdatepid=', Lowercase(Arg)) = 1 then
      UpdatePID := StrToIntDef(Copy(Arg, Length('/VoiceChatUpdatePID=') + 1, Length(Arg)), 0);
  end;
  if not IsVoiceChatUpdate() then
    Exit;
  Process := OpenProcess($00100000, False, UpdatePID);
  if Process <> 0 then
  begin
    Result := WaitForSingleObject(Process, 45000) = 0;
    CloseHandle(Process);
    if not Result then
      MsgBox('VoiceChat did not close in time. Close it and try the update again.', mbError, MB_OK);
  end;
end;
