using System;
using System.Drawing;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Web.WebView2.Core;

class Desktop : Form {
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    WebView2 view = new WebView2();
    NotifyIcon tray = new NotifyIcon();
    bool quitting;
    string url;
    void Reveal() {
        Show();
        if(WindowState==FormWindowState.Minimized)WindowState=FormWindowState.Normal;
        Activate();
    }
    async void Start(object sender, EventArgs args) {
        try {
            var env=await CoreWebView2Environment.CreateAsync(null,System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"DevNest","WebView"));
            await view.EnsureCoreWebView2Async(env);
            var core=view.CoreWebView2;
            core.Settings.AreDevToolsEnabled=false;
            core.Settings.AreDefaultContextMenusEnabled=false;
            core.NavigationStarting+=(s,e)=>{if(e.Uri!=url)e.Cancel=true;};
            core.NewWindowRequested+=(s,e)=>e.Handled=true;
            core.WebMessageReceived+=(s,e)=>{
                if(e.TryGetWebMessageAsString()=="quit"){quitting=true;Close();}
            };
            if(Array.IndexOf(Environment.GetCommandLineArgs(),"--check")>=0){
                core.NavigationCompleted+=async (s,e)=>{
                    await System.Threading.Tasks.Task.Delay(8000);
                    var value=await core.ExecuteScriptAsync("document.querySelectorAll('.meter').length");
                    if(value=="3")System.IO.File.WriteAllText(System.IO.Path.Combine(System.IO.Path.GetTempPath(),"DevNest-check-"+System.Diagnostics.Process.GetCurrentProcess().Id+".txt"),"ok");
                    quitting=true;Close();
                };
            }
            core.Navigate(url);
        } catch(Exception ex){MessageBox.Show(ex.Message);quitting=true;Close();}
    }
    Desktop(string address){
        url=address;
        Text="DevNest Studio";
        Width=1380;Height=900;MinimumSize=new Size(980,680);
        StartPosition=FormStartPosition.CenterScreen;
        BackColor=Color.FromArgb(19,20,24);
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        view.DefaultBackgroundColor=BackColor;view.Dock=DockStyle.Fill;Controls.Add(view);
        tray.Icon=Icon;tray.Text=Text;tray.Visible=true;
        tray.DoubleClick+=(s,e)=>Reveal();
        var menu=new ContextMenuStrip();
        menu.Items.Add("打开工作台",null,(s,e)=>Reveal());
        menu.Items.Add("导入项目",null,(s,e)=>{Reveal();view.ExecuteScriptAsync("if(!document.querySelector('dialog[open]'))edit()");});
        menu.Items.Add("退出并停止项目",null,(s,e)=>{Reveal();view.ExecuteScriptAsync("quit()");});
        tray.ContextMenuStrip=menu;
        FormClosing+=(s,e)=>{
            if(!quitting && e.CloseReason==CloseReason.UserClosing){
                e.Cancel=true;Hide();tray.ShowBalloonTip(1500,Text,"已收起到托盘，双击图标恢复。",ToolTipIcon.Info);
            }
        };
        FormClosed+=(s,e)=>{tray.Visible=false;tray.Dispose();};
        Shown+=Start;
    }
    [STAThread] static void Main(){
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.Run(new Desktop(Console.ReadLine()));
    }
}

