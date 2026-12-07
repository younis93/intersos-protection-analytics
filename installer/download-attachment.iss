#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "Download Attachment"
#define ExeName AppName + ".exe"

[Setup]
AppId={{6EBE9F2B-0062-415E-8E83-E6C61611D30B}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=INTERSOS
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=..\release\download-attachment
OutputBaseFilename=Download-Attachment-Setup-{#AppVersion}
SetupIconFile=download-attachment.ico
UninstallDisplayIcon={app}\{#ExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
WizardSizePercent=112
WizardSmallImageFile=download-attachment-setup.bmp
DisableWelcomePage=yes
DisableDirPage=yes
DisableReadyPage=no
DisableFinishedPage=yes
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=no
Compression=lzma2/max
SolidCompression=yes

[Messages]
ReadyLabel1=Review the installation details.
ReadyLabel2a=
ReadyLabel2b=

[Files]
Source: "..\packaging-temp\download-attachment\dist\Download Attachment\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#ExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"

[Run]
Filename: "{app}\{#ExeName}"; Flags: nowait skipifsilent

[Code]
const
  AppDescription =
    'Download Attachment lets you download files in bulk from Excel or CSV spreadsheets and pasted links. ' +
    'Review attachments before downloading, organize them into folders, and reduce file sizes with built-in compression. ' +
    'You can pause downloads and resume them later.';

var
  OverviewCard, LocationCard: TPanel;
  OverviewSurface, LocationSurface: TBitmapImage;
  OverviewTitle, OverviewBody, LocationTitle, LocationPath, ShortcutNote: TNewStaticText;

function NewCard(CardColor: TColor): TPanel;
begin
  Result := TPanel.Create(WizardForm);
  Result.Parent := WizardForm.ReadyMemo.Parent;
  Result.BevelOuter := bvNone;
  Result.Color := CardColor;
end;

function NewSurface(Card: TPanel): TBitmapImage;
var
  Bounds: TRect;
begin
  Result := TBitmapImage.Create(WizardForm);
  Result.Parent := Card;
  Result.AutoSize := False;
  Result.Stretch := True;
  Result.Bitmap.Width := 2;
  Result.Bitmap.Height := 2;
  Result.Bitmap.Canvas.Brush.Color := Card.Color;
  Bounds.Left := 0;
  Bounds.Top := 0;
  Bounds.Right := 2;
  Bounds.Bottom := 2;
  Result.Bitmap.Canvas.FillRect(Bounds);
end;

function NewLabel(ParentControl: TWinControl; const Text: String;
  FontSize: Integer; FontColor: TColor; Bold: Boolean): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := ParentControl;
  Result.Caption := Text;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.Font.Name := 'Segoe UI';
  Result.Font.Size := FontSize;
  Result.Font.Color := FontColor;
  if Bold then
    Result.Font.Style := [fsBold];
end;

procedure InitializeWizard;
begin
  OverviewCard := NewCard($00FBF5EE);
  LocationCard := NewCard($00F8F5F1);
  OverviewSurface := NewSurface(OverviewCard);
  LocationSurface := NewSurface(LocationCard);
  OverviewTitle := NewLabel(OverviewCard, 'About Download Attachment', 15, $00B9690F, True);
  OverviewBody := NewLabel(OverviewCard, AppDescription, 10, $00342212, False);
  LocationTitle := NewLabel(LocationCard, 'Install location', 10, $00342212, True);
  LocationPath := NewLabel(LocationCard, '', 9, $0073543B, False);
  ShortcutNote := NewLabel(LocationCard, 'Setup adds a desktop shortcut for quick access.', 9, $0073543B, False);
end;

procedure PlaceLabel(Control: TNewStaticText; Left, Top, Width: Integer);
begin
  Control.SetBounds(Left, Top, Width, 0);
  Control.AdjustHeight;
end;

procedure CurPageChanged(CurPageID: Integer);
var
  CardLeft, CardTop, CardWidth, Gutter, TextWidth: Integer;
begin
  if CurPageID <> wpReady then
    exit;
  CardLeft := WizardForm.ReadyMemo.Left;
  CardTop := WizardForm.ReadyMemo.Top - ScaleY(14);
  CardWidth := WizardForm.ReadyMemo.Width;
  Gutter := ScaleX(17);
  TextWidth := CardWidth - 2 * Gutter;
  WizardForm.ReadyMemo.Visible := False;

  OverviewCard.SetBounds(CardLeft, CardTop, CardWidth, 0);
  PlaceLabel(OverviewTitle, Gutter, ScaleY(12), TextWidth);
  PlaceLabel(OverviewBody, Gutter, OverviewTitle.Top + OverviewTitle.Height + ScaleY(7), TextWidth);
  OverviewCard.Height := OverviewBody.Top + OverviewBody.Height + ScaleY(15);
  OverviewSurface.SetBounds(0, 0, CardWidth, OverviewCard.Height);

  LocationCard.SetBounds(CardLeft, OverviewCard.Top + OverviewCard.Height + ScaleY(10), CardWidth, 0);
  LocationPath.Caption := WizardDirValue;
  PlaceLabel(LocationTitle, Gutter, ScaleY(10), TextWidth);
  PlaceLabel(LocationPath, Gutter, LocationTitle.Top + LocationTitle.Height + ScaleY(3), TextWidth);
  PlaceLabel(ShortcutNote, Gutter, LocationPath.Top + LocationPath.Height + ScaleY(8), TextWidth);
  LocationCard.Height := ShortcutNote.Top + ShortcutNote.Height + ScaleY(13);
  LocationSurface.SetBounds(0, 0, CardWidth, LocationCard.Height);
end;

function WebView2At(const RootKey: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(RootKey,
    'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version)
    and (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Installed: Boolean;
begin
  Result := WebView2At(HKLM32) or WebView2At(HKCU32);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode, Attempt: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\Iraq Data Analysis.exe')) or
     FileExists(ExpandConstant('{app}\INTERSOS Legal Platform.exe')) then
  begin
    Result := 'Choose a separate folder for Download Attachment.';
    exit;
  end;
  if WebView2Installed then
    exit;
  WizardForm.StatusLabel.Caption := 'Installing Microsoft Edge WebView2 Runtime...';
  ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
  if Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE,
    ewWaitUntilTerminated, ResultCode) and ((ResultCode = 0) or (ResultCode = 3010)) then
  begin
    for Attempt := 1 to 20 do
    begin
      if WebView2Installed then
        exit;
      Sleep(500);
    end;
  end;
  Result := 'Microsoft Edge WebView2 Runtime could not be installed. Check your internet connection and try again.';
end;
