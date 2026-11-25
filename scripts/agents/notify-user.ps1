param([string]$Title, [string]$Text, [string]$Url)
$window = {
    param($Title, $Text, $Url)
    Add-Type -AssemblyName PresentationFramework
    $w = [Windows.Markup.XamlReader]::Parse(@'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        WindowStyle="None" AllowsTransparency="True" Background="Transparent" Topmost="True" ShowInTaskbar="True"
        SizeToContent="Height" Width="440" WindowStartupLocation="CenterScreen" FontFamily="Segoe UI">
  <Border Background="#1F2430" CornerRadius="10" BorderBrush="#3A4150" BorderThickness="1" Padding="22">
    <StackPanel>
      <TextBlock Text="MOONLIGHT CONTROL" Foreground="#8A93A6" FontSize="11" FontWeight="SemiBold"/>
      <TextBlock x:Name="T" Foreground="#F2F4F8" FontSize="17" FontWeight="SemiBold" Margin="0,6,0,8" TextWrapping="Wrap"/>
      <TextBlock x:Name="B" Foreground="#C9CFDB" FontSize="13" TextWrapping="Wrap" Margin="0,0,0,18"/>
      <StackPanel Orientation="Horizontal" HorizontalAlignment="Right">
        <Button x:Name="C" Padding="16,7" Margin="0,0,8,0" Background="#2C3340" Foreground="#C9CFDB" BorderThickness="0" Cursor="Hand"/>
        <Button x:Name="O" Padding="16,7" Background="#4C8DFF" Foreground="White" BorderThickness="0" FontWeight="SemiBold" Cursor="Hand" IsDefault="True"/>
      </StackPanel>
    </StackPanel>
  </Border>
</Window>
'@)
    $w.FindName("T").Text = $Title
    $w.FindName("B").Text = $Text
    $w.FindName("C").Content = "Zamknij"
    $w.FindName("O").Content = "Otw$([char]0xF3)rz"
    $w.FindName("C").Add_Click({ $w.Close() })
    $w.FindName("O").Add_Click({ if ($Url -match '^https://github\.com/') { Start-Process $Url }; $w.Close() })
    $w.Add_MouseLeftButtonDown({ $w.DragMove() })
    $w.ShowDialog() | Out-Null
}
$b64 = { param($s) "'" + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("$s")) + "'" }
$dec = { param($s) "([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s)))" }
$args3 = @($Title, $Text, $Url) | ForEach-Object { & $dec (& $b64 $_) }
$cmd = "& { $window } $($args3 -join ' ')"
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($cmd))
Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile", "-STA", "-EncodedCommand", $encoded
