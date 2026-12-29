// Windows .NET Framework bootstrapper. All host integration stays in the Rust CLI.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Win32;

namespace AgentMail.Setup
{
    internal static class Install
    {
        private const string Marker = ".agent-mail-install";
        private static readonly string[] Files = {
            "agent-mail.exe", "agent-mail-codex.exe", "deepseek/index.mjs",
            "deepseek/bridge.mjs", "deepseek/cordis.patch.yml", "LICENSE"
        };

        internal static Stream Resource(string name)
        {
            return Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
        }

        internal static bool IsInstallation(string root)
        {
            return File.Exists(Path.Combine(root, Marker));
        }

        internal static string Destination(string input, bool addPath)
        {
            var path = input.Trim().Trim('"').Replace('/', '\\');
            if (path.Length < 4 || !Char.IsLetter(path[0]) || path[1] != ':' || path[2] != '\\')
                throw new IOException(UI.L("请选择本机磁盘上的安装目录。", "Choose a folder on a local drive."));
            path = Path.GetFullPath(path).TrimEnd('\\');
            if (path.Length <= 3 || path.Split('\\').Any(p => p.EndsWith(".") || p.EndsWith(" ")))
                throw new IOException(UI.L("请选择有效的子目录。", "Choose a valid subfolder."));
            if (addPath && path.IndexOfAny(new [] {';', '%'}) >= 0)
                throw new IOException(UI.L("目录名包含分号或百分号，请取消加入 PATH。",
                    "Uncheck the PATH option for folder names containing a semicolon or percent sign."));
            if (Directory.Exists(path) && Directory.EnumerateFileSystemEntries(path).Any() && !IsInstallation(path))
                throw new IOException(UI.L("目录已有其他文件。请新建空目录，或选择此前用本安装包安装的位置。",
                    "Choose an empty folder or an existing Agent Mail self-extract installation."));
            foreach (var folder in new [] { path, Path.Combine(path, "data"), Path.Combine(path, "deepseek") })
                if (Directory.Exists(folder) && (File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException(UI.L("请勿安装到联接或符号链接目录。", "Choose a folder without junctions or symbolic links."));
            return path;
        }

        private static void Unpack(string stage)
        {
            using (var stream = Resource("AgentMail.zip"))
            using (var sha = SHA256.Create())
            {
                if (BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "") != Build.Hash)
                    throw new InvalidDataException(UI.L("安装包校验失败，请重新获取安装包。", "Package checksum mismatch. Download the installer again."));
                stream.Position = 0;
                using (var archive = new ZipArchive(stream, ZipArchiveMode.Read))
                {
                    var required = new HashSet<string>(Files, StringComparer.Ordinal);
                    foreach (var entry in archive.Entries)
                    {
                        var name = entry.FullName.Replace('\\', '/');
                        if (!required.Remove(name)) throw new InvalidDataException("Unexpected package entry: " + name);
                        var dest = Path.Combine(stage, name);
                        Directory.CreateDirectory(Path.GetDirectoryName(dest));
                        using (var src = entry.Open())
                        using (var file = new FileStream(dest, FileMode.CreateNew, FileAccess.Write))
                            src.CopyTo(file);
                    }
                    if (required.Count != 0) throw new InvalidDataException("Missing package entries: " + String.Join(", ", required));
                }
            }
            File.WriteAllText(Path.Combine(stage, Marker), Build.Version);
        }

        // Only replace managed files. In particular, never move or remove the data directory.
        private static void Deploy(string root)
        {
            var stage = Directory.CreateDirectory(Path.Combine(root, ".am-stage-" + Guid.NewGuid().ToString("N"))).FullName;
            var changed = new Stack<string>();
            var created = new Stack<string>();
            bool keepBackup = false;
            try
            {
                Unpack(stage);
                foreach (var name in new [] { "deepseek", "data" })
                {
                    var dir = Path.Combine(root, name);
                    if (Directory.Exists(dir)) continue;
                    Directory.CreateDirectory(dir);
                    created.Push(dir);
                }
                foreach (var name in Files.Concat(new [] { Marker }))
                {
                    var dest = Path.Combine(root, name);
                    var source = Path.Combine(stage, name);
                    if (File.Exists(dest))
                    {
                        if ((File.GetAttributes(dest) & FileAttributes.ReparsePoint) != 0)
                            throw new IOException("Refusing a linked file: " + dest);
                        File.Replace(source, dest, source + ".old");
                    }
                    else File.Move(source, dest);
                    changed.Push(name);
                }
            }
            catch
            {
                foreach (var name in changed)
                {
                    var backup = Path.Combine(stage, name) + ".old";
                    var dest = Path.Combine(root, name);
                    try
                    {
                        if (File.Exists(backup)) File.Replace(backup, dest, null);
                        else File.Delete(dest);
                    }
                    catch { keepBackup = true; }
                }
                if (keepBackup) throw new IOException(UI.L("恢复未完成，原文件保留在 ", "Rollback incomplete. Backups remain in ") + stage);
                // Only remove empty folders that this attempt just created.
                foreach (var dir in created)
                {
                    try { Directory.Delete(dir); }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
                throw;
            }
            finally
            {
                if (!keepBackup)
                {
                    // This is a private staging directory created in root by this invocation.
                    try
                    {
                        foreach (var name in Files.Concat(new [] { Marker }))
                        {
                            var file = Path.Combine(stage, name);
                            if (File.Exists(file)) File.Delete(file);
                            if (File.Exists(file + ".old")) File.Delete(file + ".old");
                        }
                        if (Directory.Exists(Path.Combine(stage, "deepseek"))) Directory.Delete(Path.Combine(stage, "deepseek"));
                        Directory.Delete(stage);
                    }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            }
        }

        private static string Configure(string root)
        {
            var info = new ProcessStartInfo(Path.Combine(root, "agent-mail.exe"), "setup --auto") {
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            using (var child = Process.Start(info))
            {
                child.StandardInput.Close();
                var output = child.StandardOutput.ReadToEndAsync();
                var error = child.StandardError.ReadToEndAsync();
                if (!child.WaitForExit(120000))
                {
                    child.Kill();
                    throw new TimeoutException(UI.L("配置超时。请检查客户端状态后重试。", "Setup timed out. Check client status before retrying."));
                }
                var log = (output.Result + Environment.NewLine + error.Result).Trim();
                if (child.ExitCode != 0)
                {
                    if (log.Contains("No supported clients found"))
                        throw new IOException(UI.L("未检测到支持的客户端。请先安装或打开 Codex、Claude Code 或 DeepSeek Harness，再重试。",
                            "No supported client found. Install or open Codex, Claude Code or DeepSeek Harness, then retry."));
                    throw new IOException(log.Length > 0 ? log : "setup --auto exited with " + child.ExitCode);
                }
                return log;
            }
        }

        internal static string OtherInstallation()
        {
            foreach (var entry in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
            {
                var dir = entry.Trim().Trim('"');
                if (dir.Length > 2 && dir[1] == ':' && dir[2] == '\\' && dir.IndexOfAny(Path.GetInvalidPathChars()) < 0
                    && File.Exists(Path.Combine(dir, "agent-mail.exe"))) return dir;
            }
            return null;
        }

        public static string AppendPath(string current, string root)
        {
            foreach (var entry in current.Split(';'))
                if (String.Equals(Environment.ExpandEnvironmentVariables(entry.Trim().Trim('"')).TrimEnd('\\'),
                    root, StringComparison.OrdinalIgnoreCase)) return current;
            return current.TrimEnd(';') + (current.Length == 0 ? "" : ";") + root;
        }

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr SendMessageTimeout(IntPtr window, uint msg, IntPtr param, string value,
            uint flags, uint timeout, out IntPtr result);

        private static void AddToUserPath(string root)
        {
            using (var env = Registry.CurrentUser.CreateSubKey("Environment"))
            {
                var raw = env.GetValue("Path", null, RegistryValueOptions.DoNotExpandEnvironmentNames);
                var old = (string)raw ?? "";
                var updated = AppendPath(old, root);
                if (old == updated) return;
                env.SetValue("Path", updated, raw == null ? RegistryValueKind.ExpandString : env.GetValueKind("Path"));
            }
            IntPtr ignored;
            SendMessageTimeout(new IntPtr(0xffff), 0x1a, IntPtr.Zero, "Environment", 2, 2000, out ignored);
        }

        internal static string Run(string path, bool addPath, bool retry, Action deployed)
        {
            var root = Destination(path, addPath);
            Directory.CreateDirectory(root);
            using (var guard = new FileStream(Path.Combine(root, ".agent-mail-install.lock"), FileMode.CreateNew,
                FileAccess.Write, FileShare.None, 1, FileOptions.DeleteOnClose))
            {
                if (!retry) Deploy(root);
                else if (!IsInstallation(root)) throw new IOException(UI.L("安装目录已更改。", "Installation folder changed."));
                deployed();
                if (addPath) AddToUserPath(root);
                return Configure(root);
            }
        }
    }
}
