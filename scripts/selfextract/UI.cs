using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using Forms = System.Windows.Forms;

namespace AgentMail.Setup
{
    public sealed class UI
    {
        private readonly Window window;
        private readonly TextBlock heading, subtitle;
        private readonly TextBox location, details;
        private readonly Expander panel;
        private readonly Button browse, primary, dismiss;
        private readonly CheckBox addPath;
        private bool busy, installed, complete;

        internal static string L(string zh, string en)
        {
            return CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "zh" ? zh : en;
        }

        [STAThread]
        public static void Main()
        {
            try { new Application().Run(CreateWindow()); }
            catch (Exception e) { MessageBox.Show(e.GetBaseException().Message, "Agent Mail", MessageBoxButton.OK, MessageBoxImage.Error); }
        }

        public static Window CreateWindow() { return new UI().window; }
        private T Find<T>(string name) where T : FrameworkElement { return (T)window.FindName(name); }

        private UI()
        {
            using (var stream = Install.Resource("Window.xaml"))
                window = (Window)XamlReader.Load(stream);
            window.Title = L("安装 Agent Mail", "Agent Mail Setup");
            Find<TextBlock>("Version").Text = "v" + Build.Version + "    ·    Windows x64";
            heading = Find<TextBlock>("Heading");
            subtitle = Find<TextBlock>("Subtitle");
            heading.Text = L("选择安装位置", "Choose an installation folder");
            var data = Environment.GetEnvironmentVariable("AGENT_MAIL_DATA");
            subtitle.Text = String.IsNullOrEmpty(data)
                ? L("为当前用户安装。邮箱和设备数据保存在安装目录下的 data 文件夹。",
                    "Install for this user. Mail and device data stay in the data folder here.")
                : L("已设置 AGENT_MAIL_DATA，继续使用数据目录 ", "Using the existing AGENT_MAIL_DATA folder ") + data;
            location = Find<TextBox>("Location");
            var other = Install.OtherInstallation();
            bool upgrade = other != null && Install.IsInstallation(other);
            location.Text = upgrade ? other : Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Agent Mail");
            System.Windows.Automation.AutomationProperties.SetName(location, heading.Text);
            browse = Find<Button>("Browse");
            browse.Content = L("浏览…", "Browse…");
            browse.Click += Browse;
            addPath = Find<CheckBox>("AddPath");
            addPath.Content = L("加入用户 PATH，方便在新终端运行 agent-mail", "Add to my PATH to use agent-mail in new terminals");
            addPath.IsChecked = other == null;
            if (other != null)
            {
                var conflict = Find<TextBlock>("Conflict");
                conflict.Text = upgrade
                    ? L("已选中原安装目录。原地更新会保留 data 文件夹。", "Previous installation selected. Updating keeps the data folder.")
                    : L("PATH 中已有 Agent Mail。为避免使用不同的邮箱库，建议继续使用原安装。",
                        "Agent Mail is already on PATH. A different folder can create a separate mailbox database.");
                conflict.Visibility = Visibility.Visible;
            }
            Find<TextBlock>("Note").Text = L("安装后将自动配置检测到的 Codex、Claude Code 和 DeepSeek Harness。在线会话自动唤醒可能消耗模型额度。",
                "Setup will configure detected Codex, Claude Code and DeepSeek Harness clients. Automatic wake may use model quota.");
            details = Find<TextBox>("Details");
            panel = Find<Expander>("DetailsPanel");
            panel.Header = L("详细信息", "Details");
            primary = Find<Button>("Primary");
            primary.Content = L("安装并配置", "Install and configure");
            primary.Click += Start;
            dismiss = Find<Button>("Dismiss");
            dismiss.Content = L("取消", "Cancel");
            dismiss.Click += delegate { window.Close(); };
            window.Closing += (s, e) => { e.Cancel = busy; };
            window.PreviewKeyDown += (s, e) => { if (e.Key == Key.Escape && !busy) window.Close(); };
        }

        private void Browse(object sender, RoutedEventArgs args)
        {
            using (var picker = new Forms.FolderBrowserDialog())
            {
                picker.Description = L("选择安装目录。非空目录下将建议新建 Agent Mail 子目录。",
                    "Choose the installation folder. An Agent Mail subfolder is suggested for non-empty folders.");
                picker.SelectedPath = location.Text;
                if (picker.ShowDialog() != Forms.DialogResult.OK) return;
                var folder = picker.SelectedPath;
                try
                {
                    if (!Install.IsInstallation(folder) && Directory.EnumerateFileSystemEntries(folder).Any())
                        folder = Path.Combine(folder, "Agent Mail");
                }
                catch (Exception e) { Report(e.Message); return; }
                location.Text = folder;
                panel.Visibility = Visibility.Collapsed;
            }
        }

        private void Report(string message)
        {
            details.Text = message;
            panel.Visibility = Visibility.Visible;
            panel.IsExpanded = !complete;
            details.ScrollToEnd();
        }

        private void Busy(bool active)
        {
            busy = active;
            primary.IsEnabled = dismiss.IsEnabled = !busy;
            location.IsReadOnly = installed || busy;
            browse.IsEnabled = !busy;
            addPath.IsEnabled = !busy;
            Find<ProgressBar>("Progress").Visibility = active ? Visibility.Visible : Visibility.Collapsed;
        }

        private void Deployed()
        {
            installed = true;
            location.CaretIndex = location.Text.Length;
            heading.Text = L("正在配置客户端", "Configuring clients");
            subtitle.Text = L("程序已安装，正在检测客户端并更新设置。", "Agent Mail is installed. Checking clients and applying settings.");
            addPath.Visibility = Find<Border>("Notice").Visibility = Find<TextBlock>("Conflict").Visibility = Visibility.Collapsed;
            browse.Visibility = Visibility.Collapsed;
            dismiss.Content = L("关闭", "Close");
        }

        private async void Start(object sender, RoutedEventArgs args)
        {
            if (busy) return;
            var folder = location.Text;
            bool path = addPath.IsChecked == true;
            if (complete)
            {
                try
                {
                    Process.Start(new ProcessStartInfo(Path.Combine(folder, "agent-mail.exe"), "tui") {
                        WorkingDirectory = folder, UseShellExecute = true
                    });
                    window.Close();
                }
                catch (Exception e) { Report(e.Message); }
                return;
            }
            try
            {
                location.Text = folder = Install.Destination(folder, path);
                panel.Visibility = Visibility.Collapsed;
                Busy(true);
                heading.Text = L("正在安装", "Installing Agent Mail");
                var culture = CultureInfo.CurrentUICulture;
                bool retry = installed;
                string log = await Task.Run(() => {
                    var original = CultureInfo.CurrentUICulture;
                    Thread.CurrentThread.CurrentUICulture = culture;
                    try { return Install.Run(folder, path, retry, () => window.Dispatcher.Invoke(Deployed)); }
                    finally { Thread.CurrentThread.CurrentUICulture = original; }
                });
                complete = true;
                heading.Text = L("安装和配置已完成", "Installation complete");
                subtitle.Text = L("重新打开已配置的客户端。VS Code 请执行 Developer: Reload Window。",
                    "Restart configured clients. In VS Code, run Developer: Reload Window.");
                primary.Content = L("打开 Agent Mail", "Open Agent Mail");
                Report(log);
            }
            catch (Exception e)
            {
                heading.Text = installed ? L("已安装，配置未完成", "Installed, setup incomplete") : L("无法安装", "Could not install");
                subtitle.Text = installed ? L("请检查下方提示，解决问题后重试。已经生效的设置会保留。",
                    "Check the details below and retry. Some clients may already be configured.") :
                    L("检查目录权限，并关闭在该目录运行的 Agent Mail 后重试。",
                    "Check folder permissions and close any Agent Mail processes running from that folder.");
                primary.Content = L("重试", "Retry");
                Report(e.GetBaseException().Message);
            }
            finally { Busy(false); }
        }
    }
}
