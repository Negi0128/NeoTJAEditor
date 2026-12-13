; NeoTJAEditor の小さなインストーラー。組み立ては build_installer.py から行う
; (鍵の中身を build/installer/token.inc に書いてからこれを読ませるため)。
;
; 本体の exe は入れていない。実行中に GitHub の最新リリースから落とす。
; リポジトリを非公開にしても落とせるよう、更新と同じ鍵を使う(neotja/updater.py)。
; 鍵が断られたら鍵なしでやり直す。

#include TokenInc

#ifdef TESTMODE
  #define AppTitle "NeoTJAEditor Test"
  #define RunFlags " unchecked"
  #define FallbackSettings "{src}\fallback_settings.json"
#else
  #define AppTitle "NeoTJAEditor"
  #define RunFlags ""
  #define FallbackSettings "{localappdata}\NeoTJAEditor\settings.json"
#endif

[Setup]
#ifdef TESTMODE
AppId=NeoTJAEditorTest
#else
AppId={{6D0B4A0E-5B0C-4C53-9D3F-7E2A1C9F4B15}
#endif
AppName={#AppTitle}
AppVerName={#AppTitle}
AppVersion=1
AppPublisher=Negi0128
DefaultDirName={autopf}\{#AppTitle}
; 管理者権限は求めない。アプリは自分で exe を入れ替え、隣に設定を書くため。
PrivilegesRequired=lowest
DisableWelcomePage=yes
DisableDirPage=no
DirExistsWarning=no
DisableProgramGroupPage=yes
DisableReadyPage=yes
WizardStyle=modern
SetupIconFile=..\app_icon.ico
WizardSmallImageFile={#SmallImage}
WizardImageFile={#LargeImage}
WizardImageBackColor=white
UninstallDisplayIcon={app}\NeoTJAEditor.exe
UninstallDisplayName={#AppTitle}
OutputBaseFilename=NeoTJAEditorSetup
Compression=lzma2/max
SolidCompression=yes

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[Messages]
SetupWindowTitle=%1 セットアップ
WizardSelectDir=インストール先
WizardInstalling=インストール中
WizardPreparing=ダウンロード
SelectDirDesc=%n
InstallingLabel=%n
FinishedHeadingLabel=インストールが終わりました
FinishedLabel=%n
FinishedLabelNoIcons=%n
ClickFinish=%n

[Files]
Source: "{tmp}\NeoTJAEditor.exe"; DestDir: "{app}"; Flags: external ignoreversion
Source: "{code:SystemSource}\*"; DestDir: "{app}\System"; Flags: external ignoreversion recursesubdirs createallsubdirs; Check: WantSystem

[Icons]
Name: "{autoprograms}\{#AppTitle}"; Filename: "{app}\NeoTJAEditor.exe"
Name: "{autodesktop}\{#AppTitle}"; Filename: "{app}\NeoTJAEditor.exe"; Check: WantDesktopIcon

[Run]
Filename: "{app}\NeoTJAEditor.exe"; Description: "NeoTJAEditor を起動する"; Flags: postinstall nowait skipifsilent{#RunFlags}

[Code]
const
  API_LATEST = 'https://api.github.com/repos/Negi0128/NeoTJAEditor/releases/latest';
  ASSET_PREFIX = 'https://api.github.com/repos/Negi0128/NeoTJAEditor/releases/assets/';
  ASSET_NAME = 'NeoTJAEditor.exe';
  WINHTTP_ENABLE_REDIRECTS = 6;
  MAX_NAME = 32;

var
  DownloadPage: TDownloadWizardPage;
  SystemPage, NamePage: TWizardPage;
  DesktopCheck, NoSystemCheck: TNewCheckBox;
  SystemEdit, NameEdit: TNewEdit;
  SystemButton: TNewButton;
  SystemStatus: TNewStaticText;

{ ------------------------------------------------------------ GitHub }

function Token: String;
var
  I, B: Integer;
  K: String;
begin
  Result := '';
  K := '{#TokenKey}';
  for I := 0 to Length('{#TokenData}') div 2 - 1 do begin
    B := StrToInt('$' + Copy('{#TokenData}', I * 2 + 1, 2));
    Result := Result + Chr(B xor Ord(K[(I mod Length(K)) + 1]));
  end;
end;

{ 1回の GET。転送は追わない(転送先に鍵を渡さず、場所だけ受け取るため)。 }
function HttpGet(const Url, Accept: String; UseToken: Boolean; var Body, Location: String): Integer;
var
  R: Variant;
begin
  Body := '';
  Location := '';
  R := CreateOleObject('WinHttp.WinHttpRequest.5.1');
  R.Open('GET', Url, False);
  R.SetTimeouts(15000, 15000, 30000, 30000);
  R.Option[WINHTTP_ENABLE_REDIRECTS] := False;
  R.SetRequestHeader('User-Agent', 'NeoTJAEditor-Setup');
  R.SetRequestHeader('Accept', Accept);
  R.SetRequestHeader('X-GitHub-Api-Version', '2022-11-28');
  if UseToken then
    R.SetRequestHeader('Authorization', 'Bearer ' + Token);
  R.Send;
  Result := R.Status;
  if Result = 302 then
    Location := R.GetResponseHeader('Location')
  else if Result = 200 then
    Body := R.ResponseText;
end;

function GitHubGet(const Url, Accept: String; var Body, Location: String): Integer;
begin
  Result := 0;
  if Token <> '' then
    Result := HttpGet(Url, Accept, True, Body, Location);
#ifndef TOKENONLY
  if (Result = 0) or (Result = 401) or (Result = 403) or (Result = 404) then
    Result := HttpGet(Url, Accept, False, Body, Location);
#endif
end;

function TextBetween(const S, Head, Tail: String): String;
var
  P: Integer;
begin
  Result := '';
  P := Pos(Head, S);
  if P = 0 then Exit;
  Result := Copy(S, P + Length(Head), Length(S));
  P := Pos(Tail, Result);
  if P = 0 then Result := '' else Result := Copy(Result, 1, P - 1);
end;

{ 最新リリースの exe の、落とす場所と SHA-256。だめなら例外。 }
procedure FindAsset(var Url, Sha: String);
var
  Body, Loc, Rest, Part, Id: String;
  P, Code: Integer;
begin
  Code := GitHubGet(API_LATEST, 'application/vnd.github+json', Body, Loc);
  if Code <> 200 then
    RaiseException('GitHub (' + IntToStr(Code) + ')');
  StringChangeEx(Body, '": ', '":', True);
  { 添付ファイルは "url" から始まるので、そこで区切って名前を見る }
  Rest := Body;
  Id := '';
  while Id = '' do begin
    P := Pos('"url":"' + ASSET_PREFIX, Rest);
    if P = 0 then
      RaiseException('リリースに ' + ASSET_NAME + ' がありません');
    Rest := Copy(Rest, P + Length('"url":"' + ASSET_PREFIX), Length(Rest));
    Part := Rest;
    P := Pos('"browser_download_url"', Part);
    if P > 0 then Part := Copy(Part, 1, P);
    if Pos('"name":"' + ASSET_NAME + '"', Part) > 0 then begin
      Id := Copy(Part, 1, Pos('"', Part) - 1);
      Sha := TextBetween(Part, '"digest":"sha256:', '"');
    end;
  end;
  Code := GitHubGet(ASSET_PREFIX + Id, 'application/octet-stream', Body, Loc);
  if (Code <> 302) or (Loc = '') then
    RaiseException('GitHub (' + IntToStr(Code) + ')');
  Url := Loc;
end;

{ ------------------------------------------------------------ System }

function ValidSystem(const Dir: String): Boolean;
begin
  Result := (Dir <> '') and DirExists(AddBackslash(Dir) + 'TNDE-R\Graphics')
    and DirExists(AddBackslash(Dir) + 'TNDE-R\Sounds');
end;

{ 選ばれた場所の System。1つ上のフォルダを選んだときも拾う。無ければ空。 }
function SystemSource(Param: String): String;
var
  D: String;
begin
  D := RemoveBackslashUnlessRoot(Trim(SystemEdit.Text));
  if ValidSystem(D) then
    Result := D
  else if ValidSystem(AddBackslash(D) + 'System') then
    Result := AddBackslash(D) + 'System'
  else
    Result := '';
end;

function HasSystem: Boolean;
begin
  Result := ValidSystem(AddBackslash(WizardDirValue) + 'System');
end;

function WantSystem: Boolean;
begin
  Result := (not NoSystemCheck.Checked) and (SystemSource('') <> '')
    and (CompareText(SystemSource(''), ExpandConstant('{app}\System')) <> 0);
end;

function WantDesktopIcon: Boolean;
begin
  Result := DesktopCheck.Checked;
end;

procedure SystemChanged(Sender: TObject);
begin
  SystemEdit.Enabled := not NoSystemCheck.Checked;
  SystemButton.Enabled := not NoSystemCheck.Checked;
  if NoSystemCheck.Checked or (Trim(SystemEdit.Text) = '') then
    SystemStatus.Caption := ''
  else if SystemSource('') <> '' then begin
    SystemStatus.Caption := '✓ TNDE-R が見つかりました';
    SystemStatus.Font.Color := $3D8017;
  end else begin
    SystemStatus.Caption := 'TNDE-R が見つかりません';
    SystemStatus.Font.Color := $2020C0;
  end;
end;

procedure SystemBrowse(Sender: TObject);
var
  D: String;
begin
  D := SystemEdit.Text;
  if BrowseForFolder('TNDE の System フォルダ', D, False) then
    SystemEdit.Text := D;
end;

{ ------------------------------------------------------------ 設定 }

{ 前から使っている人の設定には触らない。 }
function HasSettings: Boolean;
begin
  Result := FileExists(AddBackslash(WizardDirValue) + 'settings.json')
    or FileExists(ExpandConstant('{#FallbackSettings}'));
end;

function JsonText(const S: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 1 to Length(S) do
    if (S[I] = '"') or (S[I] = '\') then
      Result := Result + '\' + S[I]
    else if Ord(S[I]) >= 32 then
      Result := Result + S[I];
end;

procedure WriteSettings;
var
  Lines: TArrayOfString;
  N, Warn: String;
begin
  if HasSettings then Exit;
  N := Trim(NameEdit.Text);
  if N = '' then N := 'どんちゃん';
  if NoSystemCheck.Checked then Warn := 'false' else Warn := 'true';
  SetArrayLength(Lines, 4);
  Lines[0] := '{';
  Lines[1] := '  "nameplate_name": "' + JsonText(N) + '",';
  Lines[2] := '  "warn_missing_system": ' + Warn;
  Lines[3] := '}';
  if not SaveStringsToUTF8FileWithoutBOM(ExpandConstant('{app}\settings.json'), Lines, False) then
    Log('settings.json を書けませんでした');
end;

{ 前の Neo を消してから入れ直した人の設定には、もう無い System の場所が残って
  いて、起動のたびに警告が出る。入れた先に System があるときだけ、その1行を
  空にする。まだ使える場所の指定と、ほかの設定には触らない。 }
procedure ForgetDeadSystem(const Path: String);
var
  Lines: TArrayOfString;
  I, P, E: Integer;
  S, V: String;
begin
  if not HasSystem or not FileExists(Path) then Exit;
  if not LoadStringsFromFile(Path, Lines) then Exit;
  for I := 0 to GetArrayLength(Lines) - 1 do begin
    P := Pos('"system_dir": "', Lines[I]);
    if (P = 0) or (Trim(Copy(Lines[I], 1, P - 1)) <> '') then Continue;
    V := TextBetween(Lines[I], '"system_dir": "', '"');
    StringChangeEx(V, '\\', '\', True);
    StringChangeEx(V, '/', '\', True);
    if (V = '') or ValidSystem(V) then Exit;
    P := P + Length('"system_dir": "');
    { 閉じる " の場所。それより後ろ(カンマ)はそのまま残す }
    E := P;
    while (E <= Length(Lines[I])) and (Lines[I][E] <> '"') do E := E + 1;
    Log('system_dir ' + IntToStr(P) + '-' + IntToStr(E) + ' / ' + IntToStr(Length(Lines[I])));
    if E > Length(Lines[I]) then Exit;
    S := Lines[I];
    Delete(S, P, E - P);
    Lines[I] := S;
    if not SaveStringsToUTF8FileWithoutBOM(Path, Lines, False) then
      Log('system_dir を直せませんでした');
    Exit;
  end;
end;

{ ------------------------------------------------------------ 画面 }

procedure InitializeWizard;
var
  W: Integer;
begin
  { インストール先 }
  WizardForm.SelectDirBitmapImage.Visible := False;
  WizardForm.SelectDirLabel.Visible := False;
  WizardForm.SelectDirBrowseLabel.Visible := False;
  { 落とす本体と System が入っていない数字なので出さない }
  WizardForm.DiskSpaceLabel.Visible := False;
  WizardForm.DirEdit.Top := ScaleY(8);
  WizardForm.DirBrowseButton.Top := WizardForm.DirEdit.Top - ScaleY(1);
  DesktopCheck := TNewCheckBox.Create(WizardForm);
  DesktopCheck.Parent := WizardForm.SelectDirPage;
  DesktopCheck.Left := WizardForm.DirEdit.Left;
  DesktopCheck.Top := WizardForm.DirEdit.Top + WizardForm.DirEdit.Height + ScaleY(16);
  DesktopCheck.Width := WizardForm.SelectDirPage.Width;
  DesktopCheck.Height := ScaleY(20);
  DesktopCheck.Caption := 'デスクトップにショートカットを作る';
#ifndef TESTMODE
  DesktopCheck.Checked := True;
#endif

  { System }
  SystemPage := CreateCustomPage(wpSelectDir, 'TNDE の System フォルダ', '');
  W := SystemPage.SurfaceWidth;
  SystemButton := TNewButton.Create(SystemPage);
  SystemButton.Parent := SystemPage.Surface;
  SystemButton.Caption := WizardForm.DirBrowseButton.Caption;
  SystemButton.Width := WizardForm.DirBrowseButton.Width;
  SystemButton.Height := WizardForm.DirBrowseButton.Height;
  SystemButton.Left := W - SystemButton.Width;
  SystemButton.Top := ScaleY(7);
  SystemButton.OnClick := @SystemBrowse;
  SystemEdit := TNewEdit.Create(SystemPage);
  SystemEdit.Parent := SystemPage.Surface;
  SystemEdit.Top := ScaleY(8);
  SystemEdit.Width := SystemButton.Left - ScaleX(10);
  SystemStatus := TNewStaticText.Create(SystemPage);
  SystemStatus.Parent := SystemPage.Surface;
  SystemStatus.Top := SystemEdit.Top + SystemEdit.Height + ScaleY(8);
  SystemStatus.Caption := '';
  NoSystemCheck := TNewCheckBox.Create(SystemPage);
  NoSystemCheck.Parent := SystemPage.Surface;
  NoSystemCheck.Top := SystemStatus.Top + ScaleY(32);
  NoSystemCheck.Width := W;
  NoSystemCheck.Height := ScaleY(20);
  NoSystemCheck.Caption := 'System をコピーしない(内蔵の見た目と音を使う)';
  SystemEdit.OnChange := @SystemChanged;
  NoSystemCheck.OnClick := @SystemChanged;
  SystemEdit.Text := ExpandConstant('{param:SYSTEM|}');

  { ネームプレート }
  NamePage := CreateCustomPage(SystemPage.ID, 'ネームプレートの名前', '');
  NameEdit := TNewEdit.Create(NamePage);
  NameEdit.Parent := NamePage.Surface;
  NameEdit.Top := ScaleY(8);
  NameEdit.Width := W;
  NameEdit.MaxLength := MAX_NAME;
  NameEdit.Text := ExpandConstant('{param:PLATE|どんちゃん}');

  DownloadPage := CreateDownloadPage('ダウンロード', '', nil);
  DownloadPage.ShowBaseNameInsteadOfUrl := True;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if PageID = SystemPage.ID then
    Result := HasSystem
  else if PageID = NamePage.ID then
    Result := HasSettings;
end;

{ この次がもうインストールなら、ボタンもそう書く。 }
procedure CurPageChanged(CurPageID: Integer);
var
  Last: Boolean;
begin
  Last := (CurPageID = NamePage.ID)
    or ((CurPageID = SystemPage.ID) and HasSettings)
    or ((CurPageID = wpSelectDir) and HasSystem and HasSettings);
  if Last then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall)
  else if (CurPageID = wpSelectDir) or (CurPageID = SystemPage.ID) then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonNext);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = SystemPage.ID) and (not NoSystemCheck.Checked)
      and (SystemSource('') = '') then begin
    SuppressibleMsgBox('TNDE-R の入った System フォルダを選んでください。', mbError, MB_OK, IDOK);
    Result := False;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Url, Sha: String;
begin
  Result := '';
  DownloadPage.Clear;
  DownloadPage.Show;
  try
    try
      FindAsset(Url, Sha);
      DownloadPage.Add(Url, ASSET_NAME, Sha);
      DownloadPage.Download;
    except
      if DownloadPage.AbortedByUser then
        Result := 'ダウンロードを中止しました。'
      else
        Result := 'NeoTJAEditor をダウンロードできませんでした。' #13#10 + GetExceptionMessage;
    end;
  finally
    DownloadPage.Hide;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    WriteSettings;
    ForgetDeadSystem(ExpandConstant('{app}\settings.json'));
    ForgetDeadSystem(ExpandConstant('{#FallbackSettings}'));
  end;
end;
