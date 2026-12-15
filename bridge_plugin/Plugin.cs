using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Assets.Api;
using Assets.Api.Client;
using Assets.Api.MemoryDB;
using Assets.GameUi.Service;
using BepInEx;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;
using Il2CppInterop.Runtime;
using Il2CppInterop.Runtime.Injection;
using NoaDebugger;
using System.Text.RegularExpressions;
using TMPro;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace MuvLuvBridge;

[BepInPlugin("com.muvluvassist.bridge", "MuvLuvBridge", "1.0.0")]
public class Plugin : BasePlugin
{
    internal static ManualLogSource LogSource;
    internal static readonly ConcurrentQueue<PendingRequest> Queue = new();
    internal const float MinTimeScale = 1.0f;
    internal const float MaxTimeScale = 10.0f;
    internal static volatile bool BypassSkipLock = false;
    internal static volatile float MenuTimeScale = 1.0f;
    internal static volatile bool NoaDebuggerVisible = false;
    internal static volatile MemoryDB LiveMemoryDb = null;
    internal static volatile MazeStateService LiveMazeStateService = null;
    internal static volatile int LiveLobbyArea = 0;
    internal static volatile object LiveTuneUpController = null;
    internal static PropertyInfo TuneUpOreProp = null;
    internal static PropertyInfo TuneUpCategoryProp = null;
    internal static PropertyInfo TuneUpMagnificationProp = null;
    internal static PropertyInfo TuneUpLimitIncreasedProp = null;
    internal static volatile string LastBattleOutcome = null;
    internal static volatile string LastBattleType = null;
    internal static volatile object LiveBattleController = null;
    internal static volatile object LiveHudOverseer = null;
    internal static volatile bool BattleSkipArmed = false;
    internal static volatile bool BattleSkipFired = false;
    internal static MethodInfo HandleSkipMethod = null;
    internal static MethodInfo SetSkipAvailMethod = null;
    internal static MethodInfo ProcessSkipClickMethod = null;
    private static bool _loggedMemoryDbCapture = false;
    private Harmony _harmony;
    private HttpListener _listener;
    private CancellationTokenSource _cts;

    public override void Load()
    {
        LogSource = Log;
        Application.runInBackground = true;
        ClassInjector.RegisterTypeInIl2Cpp<BridgeBehaviour>();
        var go = new GameObject("MuvLuvBridgeHost");
        UnityEngine.Object.DontDestroyOnLoad(go);
        go.hideFlags = HideFlags.HideAndDontSave;
        go.AddComponent<BridgeBehaviour>();

        _harmony = new Harmony("com.muvluv.bridge");
        PatchMemoryDb(_harmony);
        PatchMazeState(_harmony);
        PatchMazeTop(_harmony);
        PatchBattle(_harmony);
        PatchTuneUpStore(_harmony);

        _cts = new CancellationTokenSource();
        _listener = new HttpListener();
        _listener.Prefixes.Add("http://127.0.0.1:8766/");
        _listener.Start();
        new Thread(ListenThread) { IsBackground = true }.Start();
        Log.LogInfo("MuvLuvBridge listening on http://127.0.0.1:8766/");
    }

    private static void PatchMemoryDb(Harmony harmony)
    {
        var postfix = new HarmonyMethod(typeof(MemoryDbPatches), nameof(MemoryDbPatches.CapturePostfix));
        var pp = typeof(MemoryDB).GetMethod("ProcessPresent", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
        if (pp != null)
        {
            harmony.Patch(pp, postfix: postfix);
            LogSource?.LogInfo("Harmony patched MemoryDB.ProcessPresent");
        }
        else
        {
            LogSource?.LogWarning("MemoryDB.ProcessPresent not found for Harmony patch");
        }
    }

    internal static void CaptureMemoryDb(MemoryDB instance)
    {
        if (instance == null)
            return;
        bool incomingHasChars = instance.Characters != null && instance.Characters.Count > 0;
        bool existingHasChars = LiveMemoryDb != null && LiveMemoryDb.Characters != null && LiveMemoryDb.Characters.Count > 0;
        if (LiveMemoryDb == null || incomingHasChars || !existingHasChars)
            LiveMemoryDb = instance;
        if (!_loggedMemoryDbCapture && incomingHasChars)
        {
            _loggedMemoryDbCapture = true;
            LogSource?.LogInfo($"Captured populated live MemoryDB instance (Characters={instance.Characters.Count})");
        }
    }

    private static void PatchMazeState(Harmony harmony)
    {
        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var postfix = new HarmonyMethod(typeof(MazeStatePatches), nameof(MazeStatePatches.CapturePostfix));

        string[] methodNames = { "Initialize", "GetState", "Publish", "PostStart" };
        for (int i = 0; i < methodNames.Length; i++)
        {
            string mName = methodNames[i];
            try
            {
                var method = typeof(MazeStateService).GetMethod(mName, flags);
                if (method != null)
                {
                    harmony.Patch(method, postfix: postfix);
                    LogSource?.LogInfo($"Harmony patched MazeStateService.{mName}");
                }
                else
                {
                    LogSource?.LogWarning($"MazeStateService.{mName} not found for Harmony patch");
                }
            }
            catch (Exception ex)
            {
                LogSource?.LogWarning($"Failed to Harmony patch MazeStateService.{mName}: {ex.Message}");
            }
        }
    }

    private static void PatchMazeTop(Harmony harmony)
    {
        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        try
        {
            var topType = typeof(MazeStateService).Assembly.GetType("Assets.GameUi.Maze.Top.MazeTopController");
            if (topType == null)
            {
                LogSource?.LogWarning("MazeTopController not found in GameUi assembly");
                return;
            }
            var refreshMethod = topType.GetMethod("RefreshLevelModel", flags);
            if (refreshMethod != null)
            {
                harmony.Patch(refreshMethod, postfix: new HarmonyMethod(typeof(MazeTopPatches), nameof(MazeTopPatches.RefreshLevelModelPostfix)));
                LogSource?.LogInfo("Harmony patched MazeTopController.RefreshLevelModel");
            }
            else
            {
                LogSource?.LogWarning("MazeTopController.RefreshLevelModel not found for Harmony patch");
            }
        }
        catch (Exception ex)
        {
            LogSource?.LogWarning($"Failed to Harmony patch MazeTopController.RefreshLevelModel: {ex.Message}");
        }
    }

    private static void PatchBattle(Harmony harmony)
    {
        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var battleAsm = typeof(Assets.Battle.Cache).Assembly;
        var bcType = battleAsm.GetType("Assets.Battle.BattleController");
        if (bcType != null)
        {
            HandleSkipMethod = bcType.GetMethod("HandleSkipAction", flags);
            var bcCapturePostfix = new HarmonyMethod(typeof(BattlePatches), nameof(BattlePatches.BattleCapturePostfix));
            var playback = bcType.GetMethod("Playback", flags);
            if (playback != null)
            {
                harmony.Patch(playback, postfix: bcCapturePostfix);
                LogSource?.LogInfo("Harmony patched BattleController.Playback");
            }
            else
            {
                LogSource?.LogWarning("BattleController.Playback not found for Harmony patch");
            }
        }
        else
        {
            LogSource?.LogWarning("Assets.Battle.BattleController not found in Battle assembly");
        }

        var hudType = battleAsm.GetType("Assets.Battle.Overseers.HudOverseer");
        if (hudType != null)
        {
            ProcessSkipClickMethod = hudType.GetMethod("ProcessSkipButtonClick", flags);
            var init = hudType.GetMethod("Initialize", flags);
            if (init != null)
            {
                harmony.Patch(init, postfix: new HarmonyMethod(typeof(BattlePatches), nameof(BattlePatches.HudInitPostfix)));
                LogSource?.LogInfo("Harmony patched HudOverseer.Initialize");
            }

            var dispose = hudType.GetMethod("Dispose", flags);
            if (dispose != null)
            {
                harmony.Patch(dispose, postfix: new HarmonyMethod(typeof(BattlePatches), nameof(BattlePatches.HudDisposePostfix)));
                LogSource?.LogInfo("Harmony patched HudOverseer.Dispose");
            }

            SetSkipAvailMethod = hudType.GetMethod("SetSkipAvaiability", flags);
            if (SetSkipAvailMethod != null)
            {
                harmony.Patch(SetSkipAvailMethod, prefix: new HarmonyMethod(typeof(BattlePatches), nameof(BattlePatches.SetSkipAvaiabilityPrefix)));
                LogSource?.LogInfo("Harmony patched HudOverseer.SetSkipAvaiability");
            }
        }
        else
        {
            LogSource?.LogWarning("Assets.Battle.Overseers.HudOverseer not found in Battle assembly");
        }

        try
        {
            var rbType = battleAsm.GetType("Assets.Battle.Hud.ResultBackground");
            var showMethod = rbType?.GetMethod("Show", flags);
            if (showMethod != null)
            {
                harmony.Patch(showMethod, postfix: new HarmonyMethod(typeof(BattlePatches), nameof(BattlePatches.ResultBackgroundShowPostfix)));
                LogSource?.LogInfo("Harmony patched ResultBackground.Show");
            }
            else
            {
                LogSource?.LogWarning("ResultBackground.Show not found for Harmony patch");
            }
        }
        catch (Exception ex)
        {
            LogSource?.LogWarning("Failed to Harmony patch ResultBackground.Show: " + ex.Message);
        }
    }

    private static void PatchTuneUpStore(Harmony harmony)
    {
        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var tuType = typeof(MazeStateService).Assembly.GetType("Assets.GameUi.Maze.TuneUpStore.MazeTuneUpStoreController");
        if (tuType == null)
        {
            LogSource?.LogWarning("MazeTuneUpStoreController not found in GameUi assembly");
            return;
        }
        TuneUpOreProp = tuType.GetProperty("OreAmount", flags);
        TuneUpCategoryProp = tuType.GetProperty("Category", flags);
        TuneUpMagnificationProp = tuType.GetProperty("Magnification", flags);
        TuneUpLimitIncreasedProp = tuType.GetProperty("LimitWasIncreased", flags);

        try
        {
            var refresh = tuType.GetMethod("Refresh", flags);
            if (refresh != null)
            {
                harmony.Patch(refresh, postfix: new HarmonyMethod(typeof(TuneUpStorePatches), nameof(TuneUpStorePatches.RefreshPostfix)));
                LogSource?.LogInfo("Harmony patched MazeTuneUpStoreController.Refresh");
            }
            else
            {
                LogSource?.LogWarning("MazeTuneUpStoreController.Refresh not found for Harmony patch");
            }
        }
        catch (Exception ex)
        {
            LogSource?.LogWarning("Failed to Harmony patch MazeTuneUpStoreController.Refresh: " + ex.Message);
        }

        try
        {
            var clear = tuType.GetMethod("Clear", flags);
            if (clear != null)
            {
                harmony.Patch(clear, postfix: new HarmonyMethod(typeof(TuneUpStorePatches), nameof(TuneUpStorePatches.ClearPostfix)));
                LogSource?.LogInfo("Harmony patched MazeTuneUpStoreController.Clear");
            }
            else
            {
                LogSource?.LogWarning("MazeTuneUpStoreController.Clear not found for Harmony patch");
            }
        }
        catch (Exception ex)
        {
            LogSource?.LogWarning("Failed to Harmony patch MazeTuneUpStoreController.Clear: " + ex.Message);
        }

        try
        {
            var leave = tuType.GetMethod("Leave", flags);
            if (leave != null)
            {
                harmony.Patch(leave, postfix: new HarmonyMethod(typeof(TuneUpStorePatches), nameof(TuneUpStorePatches.ClearPostfix)));
                LogSource?.LogInfo("Harmony patched MazeTuneUpStoreController.Leave");
            }
            else
            {
                LogSource?.LogWarning("MazeTuneUpStoreController.Leave not found for Harmony patch");
            }
        }
        catch (Exception ex)
        {
            LogSource?.LogWarning("Failed to Harmony patch MazeTuneUpStoreController.Leave: " + ex.Message);
        }
    }

    internal static bool IsInBattle()
    {
        var bc = LiveBattleController;
        var hud = LiveHudOverseer;
        return bc != null || hud != null;
    }

    public override bool Unload()
    {
        MenuTimeScale = 1.0f;
        Time.timeScale = 1.0f;
        _cts?.Cancel();
        _listener?.Stop();
        _listener?.Close();
        return base.Unload();
    }

    private void ListenThread()
    {
        ListenLoopAsync(_listener, _cts.Token).GetAwaiter().GetResult();
    }

    private static void HandleContextWorker(object state)
    {
        HandleContextAsync((HttpListenerContext)state).GetAwaiter().GetResult();
    }

    private static async Task ListenLoopAsync(HttpListener listener, CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            HttpListenerContext ctx;
            try
            {
                ctx = await listener.GetContextAsync().ConfigureAwait(false);
            }
            catch
            {
                break;
            }
            ThreadPool.QueueUserWorkItem(HandleContextWorker, ctx);
        }
    }

    private static async Task HandleContextAsync(HttpListenerContext ctx)
    {
        try
        {
            var path = ctx.Request.Url?.AbsolutePath ?? "/";
            if (ctx.Request.HttpMethod == "GET" && path == "/health")
            {
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("health", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "GET" && path == "/roster")
            {
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("roster", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "GET" && path == "/account")
            {
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("account", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "GET" && path == "/state")
            {
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("state", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "GET" && path == "/ui")
            {
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("ui", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "POST" && path == "/debug/toggle")
            {
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("debug_toggle", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "POST" && path == "/battle/config")
            {
                using var reader = new StreamReader(ctx.Request.InputStream, ctx.Request.ContentEncoding ?? Encoding.UTF8);
                var body = await reader.ReadToEndAsync().ConfigureAwait(false);
                using var doc = JsonDocument.Parse(body);
                var root = doc.RootElement;
                if (root.TryGetProperty("bypass_skip_lock", out var bsl))
                    BypassSkipLock = bsl.GetBoolean();
                if (root.TryGetProperty("menu_time_scale", out var mts) || root.TryGetProperty("time_scale", out mts))
                {
                    float v = (float)mts.GetDouble();
                    if (v < MinTimeScale) v = MinTimeScale;
                    if (v > MaxTimeScale) v = MaxTimeScale;
                    MenuTimeScale = v;
                }
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("battle_config", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "POST" && path == "/battle/skip")
            {
                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("battle_skip", 0, 0, 0, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "POST" && path == "/click")
            {
                using var reader = new StreamReader(ctx.Request.InputStream, ctx.Request.ContentEncoding ?? Encoding.UTF8);
                var body = await reader.ReadToEndAsync().ConfigureAwait(false);
                using var doc = JsonDocument.Parse(body);
                var root = doc.RootElement;
                int x = root.GetProperty("x").GetInt32();
                int y = root.GetProperty("y").GetInt32();
                int holdMs = root.TryGetProperty("hold_ms", out var hp) ? hp.GetInt32() : 20;

                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("click", x, y, holdMs, tcs));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            if (ctx.Request.HttpMethod == "POST" && path == "/click_button")
            {
                using var reader = new StreamReader(ctx.Request.InputStream, ctx.Request.ContentEncoding ?? Encoding.UTF8);
                var body = await reader.ReadToEndAsync().ConfigureAwait(false);
                using var doc = JsonDocument.Parse(body);
                var root = doc.RootElement;
                string hPath = root.TryGetProperty("path", out var pp) && pp.ValueKind == JsonValueKind.String ? pp.GetString() : "";
                string expectedText = root.TryGetProperty("text", out var tp) && tp.ValueKind == JsonValueKind.String ? tp.GetString() : "";
                int x = root.TryGetProperty("x", out var xp) && xp.ValueKind == JsonValueKind.Number ? xp.GetInt32() : 0;
                int y = root.TryGetProperty("y", out var yp) && yp.ValueKind == JsonValueKind.Number ? yp.GetInt32() : 0;

                var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                Queue.Enqueue(new PendingRequest("click_button", x, y, 20, tcs, hPath, expectedText));
                var json = await tcs.Task.ConfigureAwait(false);
                await WriteJsonAsync(ctx.Response, 200, json).ConfigureAwait(false);
                return;
            }

            await WriteJsonAsync(ctx.Response, 404, "{\"error\":\"not found\"}").ConfigureAwait(false);
        }
        catch (Exception ex)
        {
            try
            {
                await WriteJsonAsync(ctx.Response, 500, JsonSerializer.Serialize(new { error = ex.Message })).ConfigureAwait(false);
            }
            catch
            {
                // ignore response write errors
            }
        }
    }

    private static async Task WriteJsonAsync(HttpListenerResponse resp, int status, string json)
    {
        var bytes = Encoding.UTF8.GetBytes(json);
        resp.StatusCode = status;
        resp.ContentType = "application/json";
        resp.ContentLength64 = bytes.Length;
        await resp.OutputStream.WriteAsync(bytes, 0, bytes.Length).ConfigureAwait(false);
        resp.OutputStream.Close();
    }
}

internal sealed class PendingRequest
{
    public readonly string Kind;
    public readonly int X;
    public readonly int Y;
    public readonly int HoldMs;
    public readonly string Path;
    public readonly string Text;
    public readonly TaskCompletionSource<string> Completion;

    public PendingRequest(string kind, int x, int y, int holdMs, TaskCompletionSource<string> completion, string path = null, string text = null)
    {
        Kind = kind;
        X = x;
        Y = y;
        HoldMs = holdMs;
        Path = path;
        Text = text;
        Completion = completion;
    }
}

public class BridgeBehaviour : MonoBehaviour
{
    public BridgeBehaviour(IntPtr ptr) : base(ptr) { }

    private void Update()
    {
        if (Plugin.MenuTimeScale > 1.0f && Time.timeScale < Plugin.MenuTimeScale)
            Time.timeScale = Plugin.MenuTimeScale;

        while (Plugin.Queue.TryDequeue(out var req))
        {
            try
            {
                if (req.Kind == "health")
                {
                    var es = EventSystem.current;
                    bool dbReady = Plugin.LiveMemoryDb != null;
                    bool inBattle = Plugin.IsInBattle();
                    bool noaVis = Plugin.NoaDebuggerVisible;
                    try { noaVis = NoaDebug.IsInitialized && NoaDebug.IsDebuggerVisible; } catch { }
                    var json = JsonSerializer.Serialize(new
                    {
                        ok = true,
                        width = Screen.width,
                        height = Screen.height,
                        has_event_system = es != null,
                        bypass_skip_lock = Plugin.BypassSkipLock,
                        menu_time_scale = Plugin.MenuTimeScale,
                        noa_debugger_visible = noaVis,
                        in_battle = inBattle,
                        memory_db_ready = dbReady
                    });
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "roster")
                {
                    var json = ReadRosterJson();
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "account")
                {
                    var json = ReadAccountJson();
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "state")
                {
                    var json = ReadStateJson();
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "ui")
                {
                    var json = ReadUiJson();
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "battle_config")
                {
                    Time.timeScale = Plugin.MenuTimeScale;
                    if (Plugin.BypassSkipLock && Plugin.LiveHudOverseer != null && Plugin.SetSkipAvailMethod != null)
                    {
                        try
                        {
                            Plugin.SetSkipAvailMethod.Invoke(Plugin.LiveHudOverseer, new object[] { true });
                        }
                        catch (Exception ex)
                        {
                            Plugin.LogSource?.LogError("SetSkipAvaiability failed: " + ex);
                        }
                    }
                    var json = JsonSerializer.Serialize(new
                    {
                        ok = true,
                        bypass_skip_lock = Plugin.BypassSkipLock,
                        menu_time_scale = Plugin.MenuTimeScale
                    });
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "debug_toggle")
                {
                    var json = ToggleNoaDebuggerJson();
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "battle_skip")
                {
                    var json = InvokeBattleSkipJson();
                    req.Completion.TrySetResult(json);
                }
                else if (req.Kind == "click_button")
                {
                    var (clicked, targetName) = DispatchClickButton(req.Path, req.Text, req.X, req.Y);
                    var json = JsonSerializer.Serialize(new
                    {
                        clicked,
                        target = targetName
                    });
                    req.Completion.TrySetResult(json);
                }
                else
                {
                    var (clicked, targetName) = DispatchClick(req.X, req.Y);
                    var json = JsonSerializer.Serialize(new
                    {
                        clicked,
                        target = targetName
                    });
                    req.Completion.TrySetResult(json);
                }
            }
            catch (Exception ex)
            {
                req.Completion.TrySetException(ex);
            }
        }
    }

    private static (bool clicked, string target) DispatchClick(int topLeftX, int topLeftY)
    {
        var es = EventSystem.current;
        if (es == null)
            return (false, null);

        var pointer = new PointerEventData(es)
        {
            position = new Vector2(topLeftX, Screen.height - topLeftY),
            button = PointerEventData.InputButton.Left
        };

        var results = new Il2CppSystem.Collections.Generic.List<RaycastResult>();
        es.RaycastAll(pointer, results);
        if (results.Count == 0)
            return (false, null);

        GameObject hitGo = null;
        for (int i = 0; i < results.Count; i++)
        {
            var cand = results[i].gameObject;
            if (cand == null)
                continue;
            var btn = cand.GetComponentInParent<Button>();
            if (btn != null && btn.IsInteractable())
            {
                hitGo = btn.gameObject;
                break;
            }
            var clickHandler = ExecuteEvents.GetEventHandler<IPointerClickHandler>(cand);
            if (clickHandler != null)
            {
                hitGo = clickHandler;
                break;
            }
        }
        if (hitGo == null)
            hitGo = results[0].gameObject;
        if (hitGo == null)
            return (false, null);

        pointer.pointerPress = ExecuteEvents.ExecuteHierarchy(hitGo, pointer, ExecuteEvents.pointerDownHandler);
        ExecuteEvents.ExecuteHierarchy(hitGo, pointer, ExecuteEvents.pointerUpHandler);
        ExecuteEvents.ExecuteHierarchy(hitGo, pointer, ExecuteEvents.pointerClickHandler);
        return (true, hitGo.name);
    }

    private static (bool clicked, string target) DispatchClickButton(string hierarchyPath, string expectedText, int fallbackX, int fallbackY)
    {
        bool hasPath = !string.IsNullOrEmpty(hierarchyPath);
        string wantedText = (expectedText ?? "").Trim();
        bool hasText = !string.IsNullOrEmpty(wantedText);

        if (hasPath || hasText)
        {
            var es = EventSystem.current;
            var btns = UnityEngine.Object.FindObjectsOfType<Button>(false);
            if (btns != null)
            {
                Button matched = null;
                Button substringMatch = null;
                bool hasCoords = fallbackX > 0 && fallbackY > 0;
                long bestDistSq = long.MaxValue;
                long bestSubDistSq = long.MaxValue;
                int screenH = hasCoords ? Screen.height : 0;
                var corners = hasCoords ? new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<Vector3>(4) : null;

                long GetDistSq(Button candidate)
                {
                    if (!hasCoords)
                        return 0;
                    try
                    {
                        var rt = candidate.GetComponent<RectTransform>();
                        if (rt == null)
                            return long.MaxValue - 1;
                        var canvas = candidate.GetComponentInParent<Canvas>();
                        Camera cam = null;
                        if (canvas != null && canvas.renderMode != RenderMode.ScreenSpaceOverlay)
                            cam = canvas.worldCamera;
                        rt.GetWorldCorners(corners);
                        Vector3 mid = (corners[0] + corners[2]) * 0.5f;
                        Vector2 sp = RectTransformUtility.WorldToScreenPoint(cam, mid);
                        long dx = Mathf.RoundToInt(sp.x) - fallbackX;
                        long dy = (screenH - Mathf.RoundToInt(sp.y)) - fallbackY;
                        return dx * dx + dy * dy;
                    }
                    catch
                    {
                        return long.MaxValue - 1;
                    }
                }

                for (int i = 0; i < btns.Length; i++)
                {
                    var btn = btns[i];
                    if (btn == null || !btn.gameObject.activeInHierarchy || !btn.isActiveAndEnabled || !btn.interactable)
                        continue;
                    if (hasPath)
                    {
                        string hPath = BuildHierarchyPath(btn.transform, 4);
                        if (!string.Equals(hPath, hierarchyPath, StringComparison.OrdinalIgnoreCase))
                            continue;
                    }

                    if (!hasText)
                    {
                        if (!hasCoords)
                        {
                            matched = btn;
                            break;
                        }
                        long dSq = GetDistSq(btn);
                        if (matched == null || dSq < bestDistSq)
                        {
                            matched = btn;
                            bestDistSq = dSq;
                        }
                        continue;
                    }

                    string btnText = (ExtractButtonText(btn.gameObject) ?? "").Trim();
                    if (string.Equals(btnText, wantedText, StringComparison.OrdinalIgnoreCase))
                    {
                        if (!hasCoords)
                        {
                            matched = btn;
                            break;
                        }
                        long dSq = GetDistSq(btn);
                        if (matched == null || dSq < bestDistSq)
                        {
                            matched = btn;
                            bestDistSq = dSq;
                        }
                        continue;
                    }
                    if (btnText.IndexOf(wantedText, StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        if (!hasCoords)
                        {
                            if (substringMatch == null)
                                substringMatch = btn;
                        }
                        else
                        {
                            long dSq = GetDistSq(btn);
                            if (substringMatch == null || dSq < bestSubDistSq)
                            {
                                substringMatch = btn;
                                bestSubDistSq = dSq;
                            }
                        }
                    }
                }

                if (matched == null)
                    matched = substringMatch;

                if (matched != null)
                {
                    if (es != null)
                    {
                        var pointer = new PointerEventData(es)
                        {
                            button = PointerEventData.InputButton.Left
                        };
                        var go = matched.gameObject;
                        pointer.pointerPress = ExecuteEvents.ExecuteHierarchy(go, pointer, ExecuteEvents.pointerDownHandler);
                        ExecuteEvents.ExecuteHierarchy(go, pointer, ExecuteEvents.pointerUpHandler);
                        var clickRes = ExecuteEvents.ExecuteHierarchy(go, pointer, ExecuteEvents.pointerClickHandler);
                        if (clickRes == null)
                            matched.onClick?.Invoke();
                    }
                    else
                    {
                        matched.onClick?.Invoke();
                    }
                    return (true, matched.gameObject.name);
                }
            }
        }

        if (fallbackX > 0 && fallbackY > 0)
            return DispatchClick(fallbackX, fallbackY);
        return (false, null);
    }

    private static string ReadRosterJson()
    {
        var db = Plugin.LiveMemoryDb;
        bool dbReady = db != null;
        var list = new List<object>();
        if (db == null)
        {
            return JsonSerializer.Serialize(new
            {
                ok = false,
                memory_db_ready = false,
                table_count = 0,
                debug = "MemoryDB instance not captured yet",
                error = "MemoryDB instance not captured yet",
                characters = list
            });
        }

        try
        {
            var table = db.Characters;
            if (table == null)
            {
                return JsonSerializer.Serialize(new
                {
                    ok = false,
                    memory_db_ready = dbReady,
                    table_count = 0,
                    debug = "MemoryDB.Characters table is null",
                    error = "MemoryDB.Characters table is null",
                    characters = list
                });
            }

            int count = table.Count;
            var items = table.Items;
            string debugNote;
            if (items != null)
            {
                int ic = items.Count;
                for (int i = 0; i < ic; i++)
                {
                    var ch = items[i];
                    if (ch == null)
                        continue;
                    list.Add(new
                    {
                        character_id = ch.CharacterMasterId,
                        level = ch.Level,
                        rarity = (int)ch.CharacterRarity
                    });
                }
                debugNote = $"Read {list.Count} rows via KeyedCollection.Items (Count={count}, Items.Count={ic})";
            }
            else
            {
                var arr = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<Assets.Api.Client.Character>(count);
                table.CopyTo(arr, 0);
                for (int i = 0; i < arr.Length; i++)
                {
                    var ch = arr[i];
                    if (ch == null)
                        continue;
                    list.Add(new
                    {
                        character_id = ch.CharacterMasterId,
                        level = ch.Level,
                        rarity = (int)ch.CharacterRarity
                    });
                }
                debugNote = $"Read {list.Count} rows via CopyTo (Count={count})";
            }

            return JsonSerializer.Serialize(new
            {
                ok = true,
                memory_db_ready = dbReady,
                table_count = count,
                debug = debugNote,
                characters = list
            });
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadRosterJson failed: " + ex);
            return JsonSerializer.Serialize(new
            {
                ok = false,
                memory_db_ready = dbReady,
                table_count = 0,
                debug = ex.ToString(),
                error = ex.Message,
                characters = list
            });
        }
    }

    private static bool IsBoxedNonNullable(IntPtr ptr, out IntPtr unboxed)
    {
        unboxed = IntPtr.Zero;
        if (ptr == IntPtr.Zero)
            return false;
        IntPtr klass = IL2CPP.il2cpp_object_get_class(ptr);
        if (klass == IntPtr.Zero)
            return false;
        IntPtr namePtr = IL2CPP.il2cpp_class_get_name(klass);
        string kName = namePtr != IntPtr.Zero ? Marshal.PtrToStringAnsi(namePtr) : null;
        if (string.IsNullOrEmpty(kName) || kName.StartsWith("Nullable", StringComparison.Ordinal))
            return false;
        unboxed = IL2CPP.il2cpp_object_unbox(ptr);
        return unboxed != IntPtr.Zero;
    }

    private static bool TryGetNullableInt(Func<Il2CppSystem.Nullable<int>> getter, out int value)
    {
        value = default;
        try
        {
            var n = getter();
            if (n == null || n.Pointer == IntPtr.Zero)
                return false;
            if (IsBoxedNonNullable(n.Pointer, out var unboxed))
            {
                value = Marshal.ReadInt32(unboxed);
                return true;
            }
            if (n.HasValue)
            {
                value = n.Value;
                return true;
            }
        }
        catch { }
        return false;
    }

    private static bool TryGetNullableLong(Func<Il2CppSystem.Nullable<long>> getter, out long value)
    {
        value = default;
        try
        {
            var n = getter();
            if (n == null || n.Pointer == IntPtr.Zero)
                return false;
            if (IsBoxedNonNullable(n.Pointer, out var unboxed))
            {
                value = Marshal.ReadInt64(unboxed);
                return true;
            }
            if (n.HasValue)
            {
                value = n.Value;
                return true;
            }
        }
        catch { }
        return false;
    }

    private static bool TryGetNullableAttr(Func<Il2CppSystem.Nullable<CharacterAttributes>> getter, out CharacterAttributes value)
    {
        value = default;
        try
        {
            var n = getter();
            if (n == null || n.Pointer == IntPtr.Zero)
                return false;
            if (IsBoxedNonNullable(n.Pointer, out var unboxed))
            {
                value = (CharacterAttributes)Marshal.ReadInt32(unboxed);
                return true;
            }
            if (n.HasValue)
            {
                value = n.Value;
                return true;
            }
        }
        catch { }
        return false;
    }

    private static bool TryGetNullableCharType(Func<Il2CppSystem.Nullable<CharacterTypes>> getter, out CharacterTypes value)
    {
        value = default;
        try
        {
            var n = getter();
            if (n == null || n.Pointer == IntPtr.Zero)
                return false;
            if (IsBoxedNonNullable(n.Pointer, out var unboxed))
            {
                value = (CharacterTypes)Marshal.ReadInt32(unboxed);
                return true;
            }
            if (n.HasValue)
            {
                value = n.Value;
                return true;
            }
        }
        catch { }
        return false;
    }

    private static bool TryGetNullableDateTimeOffset(
        Func<Il2CppSystem.Nullable<Il2CppSystem.DateTimeOffset>> getter,
        out DateTimeOffset value)
    {
        value = default;
        try
        {
            var n = getter();
            if (n == null || n.Pointer == IntPtr.Zero)
                return false;
            Il2CppSystem.DateTimeOffset rawDto;
            if (IsBoxedNonNullable(n.Pointer, out _))
            {
                rawDto = n.Unbox<Il2CppSystem.DateTimeOffset>();
            }
            else if (n.HasValue)
            {
                rawDto = n.Value;
            }
            else
            {
                return false;
            }
            string iso = SafeIsoDate(rawDto);
            if (iso != null && DateTimeOffset.TryParse(iso, out value))
                return true;
        }
        catch { }
        return false;
    }

    private static string SafeIsoDate(Il2CppSystem.DateTimeOffset dto)
    {
        try
        {
            return dto.ToString("o");
        }
        catch
        {
            return null;
        }
    }

    private static string ReadAccountJson()
    {
        var db = Plugin.LiveMemoryDb;
        if (db == null)
        {
            return JsonSerializer.Serialize(new
            {
                ok = false,
                memory_db_ready = false,
                error = "MemoryDB instance not captured yet",
                characters = Array.Empty<object>(),
                character_skills = Array.Empty<object>(),
                memories = Array.Empty<object>(),
                modules = Array.Empty<object>(),
                actuators = Array.Empty<object>(),
                minings = Array.Empty<object>(),
                volunteers = Array.Empty<object>(),
                missions = Array.Empty<object>(),
                items = Array.Empty<object>(),
                currencies = Array.Empty<object>()
            });
        }

        var characters = new List<object>();
        var characterSkills = new List<object>();
        var memories = new List<object>();
        var modules = new List<object>();
        var actuators = new List<object>();
        var minings = new List<object>();
        var volunteers = new List<object>();
        var missions = new List<object>();
        var items = new List<object>();
        var currencies = new List<object>();

        try
        {
            if (db.Characters?.Items != null)
            {
                var src = db.Characters.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    characters.Add(new { character_id = r.CharacterMasterId, level = r.Level, rarity = (int)r.CharacterRarity });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Characters: " + ex.Message); }

        try
        {
            if (db.CharacterSkills?.Items != null)
            {
                var src = db.CharacterSkills.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    characterSkills.Add(new { id = r.Id, character_id = r.CharacterMasterId, skill_master_id = r.CharacterSkillMasterId, level = r.Level });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount CharacterSkills: " + ex.Message); }

        try
        {
            if (db.Memories?.Items != null)
            {
                var src = db.Memories.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    memories.Add(new { id = r.Id, memory_master_id = r.MMemoryId });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Memories: " + ex.Message); }

        try
        {
            if (db.Modules?.Items != null)
            {
                var src = db.Modules.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    modules.Add(new { id = r.Id, character_id = r.CharacterId, module_master_id = r.ModuleMasterId, tier = r.Tier, level = r.Level });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Modules: " + ex.Message); }

        try
        {
            if (db.Actuators?.Items != null)
            {
                var src = db.Actuators.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    actuators.Add(new { id = r.Id, actuator_master_id = r.ActuatorMasterId, level = r.Level });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Actuators: " + ex.Message); }

        try
        {
            if (db.Minings?.Items != null)
            {
                var src = db.Minings.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    minings.Add(new { id = r.Id, mining_master_id = r.MiningMasterId, current_level = r.CurrentLevel, point = r.Point, today_skip_count = r.TodaySkipCount });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Minings: " + ex.Message); }

        try
        {
            if (db.Volunteers?.Items != null)
            {
                var src = db.Volunteers.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    string startedAt = null;
                    try { if (r.StartedAt != null && r.StartedAt.HasValue) startedAt = SafeIsoDate(r.StartedAt.Value); } catch { }
                    volunteers.Add(new { id = r.Id, volunteer_master_id = r.VolunteerMasterId, completed_count = r.CompletedCount, started_at = startedAt });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Volunteers: " + ex.Message); }

        try
        {
            if (db.Missions?.Items != null)
            {
                var src = db.Missions.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    missions.Add(new { id = r.Id, mission_master_id = r.MissionMasterId, current_count = r.CurrentCount, is_cleared = r.IsCleared, is_reward_received = r.IsRewardReceived, category = (int)r.Category });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Missions: " + ex.Message); }

        try
        {
            if (db.Items?.Items != null)
            {
                var src = db.Items.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    items.Add(new { id = r.Id, item_master_id = r.ItemMasterId, stock = r.Stock });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Items: " + ex.Message); }

        try
        {
            if (db.Currencies?.Items != null)
            {
                var src = db.Currencies.Items;
                for (int i = 0; i < src.Count; i++)
                {
                    var r = src[i];
                    if (r == null) continue;
                    currencies.Add(new { id = r.Id, money = r.Money, free_gem = r.FreeGem });
                }
            }
        }
        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadAccount Currencies: " + ex.Message); }

        return JsonSerializer.Serialize(new
        {
            ok = true,
            memory_db_ready = true,
            characters,
            character_skills = characterSkills,
            memories,
            modules,
            actuators,
            minings,
            volunteers,
            missions,
            items,
            currencies
        });
    }

    private static string ToggleNoaDebuggerJson()
    {
        try
        {
            if (!NoaDebug.IsInitialized)
            {
                NoaDebug.Initialize();
                Plugin.LogSource?.LogInfo("Initialized NoaDebug");
            }

            if (NoaDebug.IsDebuggerVisible)
                NoaDebug.Hide();
            else
                NoaDebug.Show();

            Plugin.NoaDebuggerVisible = NoaDebug.IsDebuggerVisible;
            return JsonSerializer.Serialize(new
            {
                ok = true,
                initialized = NoaDebug.IsInitialized,
                noa_debugger_visible = Plugin.NoaDebuggerVisible
            });
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ToggleNoaDebuggerJson failed: " + ex);
            return JsonSerializer.Serialize(new
            {
                ok = false,
                noa_debugger_visible = Plugin.NoaDebuggerVisible,
                error = ex.Message
            });
        }
    }

    private static string ReadStateJson()
    {
        var db = Plugin.LiveMemoryDb;
        var ms = Plugin.LiveMazeStateService;
        bool dbReady = db != null;
        bool inBattle = Plugin.IsInBattle();

        string activeScreen = null;
        try
        {
            var scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            if (scene.IsValid())
                activeScreen = scene.name;
        }
        catch { }

        int? area = null;
        string progress = null;
        string mazePhase = null;
        int? ore = null;
        int? minHpPct = null;
        int? avgHpPct = null;
        int aliveCount = 0;
        var squadHpPcts = new List<int>();
        var relicIds = new List<long>();
        var offeredRelics = new List<object>();
        var routeOptions = new List<object>();
        object eventDecision = null;
        var shopOptions = new List<object>();
        var itemSelectionOptions = new List<object>();
        object tuneupPhase = null;
        object tuneupStore = null;
        var tuneupLevels = new Dictionary<long, int>();
        var attemptsLeft = new Dictionary<string, int>();
        var simTowers = new Dictionary<string, object>();

        try
        {
            if (ms != null)
            {
                if (TryGetNullableLong(() => ms.OreAmount, out long msOre))
                    ore = (int)msOre;
                if (TryGetNullableInt(() => ms.LastReplayedLevelNumber, out int msArea))
                    area = msArea;

                var rx = ms.State;
                var st = rx != null ? rx.Value : null;
                if (st != null)
                {
                    ore = st.OreAmount;
                    mazePhase = st.Phase.ToString();
                    if (st.Progress != null)
                        progress = $"{st.Progress.CurrentStep}/{st.Progress.TotalSteps}";
                    if (st.Relics != null)
                    {
                        for (int i = 0; i < st.Relics.Length; i++)
                        {
                            if (st.Relics[i] != null)
                                relicIds.Add(st.Relics[i].RelicMasterId);
                        }
                    }
                    if (st.Characters != null && st.Characters.Length > 0)
                    {
                        var positioned = new List<int>();
                        var allHps = new List<int>();
                        for (int i = 0; i < st.Characters.Length; i++)
                        {
                            var mc = st.Characters[i];
                            if (mc == null) continue;
                            float rawHp = mc.HpPercent;
                            int pct = rawHp <= 1.0f ? (int)Math.Round(rawHp * 100.0f) : (int)Math.Round(rawHp);
                            if (pct < 0) pct = 0;
                            if (pct > 100) pct = 100;
                            allHps.Add(pct);
                            if (TryGetNullableInt(() => mc.Position, out int _pos))
                                positioned.Add(pct);
                        }
                        var activeHps = positioned.Count > 0 ? positioned : allHps;
                        if (activeHps.Count > 0)
                        {
                            squadHpPcts.AddRange(activeHps);
                            int minV = 100;
                            int sumV = 0;
                            for (int i = 0; i < activeHps.Count; i++)
                            {
                                int v = activeHps[i];
                                if (v > 0) aliveCount++;
                                if (v < minV) minV = v;
                                sumV += v;
                            }
                            minHpPct = minV;
                            avgHpPct = sumV / activeHps.Count;
                        }
                    }
                    if (TryGetNullableLong(() => st.MazeLevelMasterId, out long mazeLvlId) && db != null && db.MazeLevelsMaster != null)
                    {
                        var lvlTable = db.MazeLevelsMaster;
                        if (lvlTable.Contains(mazeLvlId))
                        {
                            var ml = lvlTable[mazeLvlId];
                            if (ml != null)
                                area = ml.LevelNumber;
                        }
                    }

                    int? tuOre = null;
                    try
                    {
                        var tuCtrl = Plugin.LiveTuneUpController;
                        if (tuCtrl != null && string.Equals(mazePhase, "TuneUp", StringComparison.OrdinalIgnoreCase))
                        {
                            var oreRx = Plugin.TuneUpOreProp?.GetValue(tuCtrl);
                            if (oreRx != null)
                            {
                                var oreVal = oreRx.GetType().GetProperty("Value")?.GetValue(oreRx);
                                if (oreVal != null)
                                    tuOre = Convert.ToInt32(oreVal);
                            }

                            string tuCat = null;
                            var catRx = Plugin.TuneUpCategoryProp?.GetValue(tuCtrl);
                            if (catRx != null)
                                tuCat = catRx.GetType().GetProperty("Value")?.GetValue(catRx)?.ToString();

                            string tuMag = null;
                            var magRx = Plugin.TuneUpMagnificationProp?.GetValue(tuCtrl);
                            if (magRx != null)
                                tuMag = magRx.GetType().GetProperty("Value")?.GetValue(magRx)?.ToString();

                            bool? tuLimitIncreased = null;
                            var limRx = Plugin.TuneUpLimitIncreasedProp?.GetValue(tuCtrl);
                            if (limRx != null)
                            {
                                var limValProp = limRx.GetType().GetProperty("Value");
                                if (limValProp != null)
                                {
                                    var limVal = limValProp.GetValue(limRx);
                                    if (limVal != null)
                                        tuLimitIncreased = Convert.ToBoolean(limVal);
                                }
                                else if (limRx is bool b)
                                {
                                    tuLimitIncreased = b;
                                }
                            }

                            var storeCards = new List<object>();
                            try
                            {
                                var uiCards = UnityEngine.Object.FindObjectsOfType<Assets.GameUi.Maze.TuneUpStore.Card.TuneUpStoreCardComponent>(false);
                                if (uiCards != null)
                                {
                                    int screenW = Screen.width;
                                    int screenH = Screen.height;
                                    var corners = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<Vector3>(4);
                                    for (int c = 0; c < uiCards.Length; c++)
                                    {
                                        try
                                        {
                                            var card = uiCards[c];
                                            if (card == null || !card.gameObject.activeInHierarchy || card.args == null)
                                                continue;
                                            var cArgs = card.args;
                                            int optId = cArgs.OptionId;
                                            string cName = cArgs.Name ?? "";
                                            int cCurLv = cArgs.CurrentLevel;
                                            string statusText = cArgs.StatusText ?? "";
                                            bool isMax = cArgs.IsMaxStatus;
                                            string disableReason = card.DisableButtonReason.ToString();
                                            int? amount = TryGetNullableInt(() => card.Amount, out int amtVal) ? amtVal : (int?)null;
                                            string bPath = null;
                                            string bText = "";
                                            bool interactable = false;
                                            int? cx = null;
                                            int? cy = null;
                                            var btn = card.PurchaseButton;
                                            if (btn != null && btn.gameObject.activeInHierarchy)
                                            {
                                                interactable = btn.isActiveAndEnabled && btn.interactable;
                                                bPath = BuildHierarchyPath(btn.transform, 4);
                                                bText = (ExtractButtonText(btn.gameObject) ?? "").Trim();
                                                var rt = btn.GetComponent<RectTransform>();
                                                if (rt != null)
                                                {
                                                    var canvas = btn.GetComponentInParent<Canvas>();
                                                    Camera cam = null;
                                                    if (canvas != null && canvas.renderMode != RenderMode.ScreenSpaceOverlay)
                                                        cam = canvas.worldCamera;
                                                    rt.GetWorldCorners(corners);
                                                    Vector3 mid = (corners[0] + corners[2]) * 0.5f;
                                                    Vector2 sp = RectTransformUtility.WorldToScreenPoint(cam, mid);
                                                    int px = Mathf.RoundToInt(sp.x);
                                                    int py = screenH - Mathf.RoundToInt(sp.y);
                                                    if (px >= 0 && py >= 0 && px <= screenW && py <= screenH)
                                                    {
                                                        cx = px;
                                                        cy = py;
                                                    }
                                                }
                                            }
                                            storeCards.Add(new
                                            {
                                                option_id = optId,
                                                name = cName,
                                                current_level = cCurLv,
                                                status_text = statusText,
                                                is_max = isMax,
                                                disable_reason = disableReason,
                                                amount,
                                                button_path = bPath,
                                                button_text = bText,
                                                interactable,
                                                x = cx,
                                                y = cy
                                            });
                                        }
                                        catch { }
                                    }
                                }
                            }
                            catch (Exception ex)
                            {
                                Plugin.LogSource?.LogWarning("ReadStateJson.tuneupStore.cards: " + ex.Message);
                            }

                            tuneupStore = new
                            {
                                active = true,
                                ore = tuOre,
                                category = tuCat,
                                magnification = tuMag,
                                limit_was_increased = tuLimitIncreased,
                                cards = storeCards
                            };
                        }
                    }
                    catch (Exception ex)
                    {
                        Plugin.LogSource?.LogWarning("ReadStateJson.tuneupStore: " + ex.Message);
                    }

                    if (st.PhaseData != null)
                    {
                        try
                        {
                            var relicPhase = st.PhaseData.TryCast<Assets.Api.Client.RelicSelectionPhaseData>();
                            if (relicPhase != null && relicPhase.Options != null)
                            {
                                for (int i = 0; i < relicPhase.Options.Length; i++)
                                {
                                    var opt = relicPhase.Options[i];
                                    if (opt == null) continue;
                                    offeredRelics.Add(new
                                    {
                                        option_id = opt.OptionId,
                                        name = opt.Name ?? "",
                                        description = opt.Description ?? "",
                                        rarity = (int)opt.Rarity
                                    });
                                }
                            }
                        }
                        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.relicPhase: " + ex.Message); }

                        try
                        {
                            var tuPhase = st.PhaseData.TryCast<Assets.Api.Client.TuneupPhaseData>();
                            if (tuPhase != null)
                            {
                                var limits = new List<object>();
                                var limitByGroup = new Dictionary<long, int>();
                                var groupNameById = new Dictionary<long, string>();
                                if (tuPhase.ExchangeLimits != null)
                                {
                                    for (int i = 0; i < tuPhase.ExchangeLimits.Length; i++)
                                    {
                                        var lim = tuPhase.ExchangeLimits[i];
                                        if (lim == null) continue;
                                        limitByGroup[lim.DailyLimitGroupId] = lim.RemainingLimit;
                                        groupNameById[lim.DailyLimitGroupId] = lim.GroupName ?? "";
                                        limits.Add(new
                                        {
                                            group_id = lim.DailyLimitGroupId,
                                            group_name = lim.GroupName ?? "",
                                            remaining_limit = lim.RemainingLimit
                                        });
                                    }
                                }

                                int? minOptCost = null;
                                int affordableCount = 0;
                                int optionsCount = tuPhase.Options != null ? tuPhase.Options.Length : 0;
                                int curOre = tuOre ?? ore ?? 0;
                                var optionEntries = new List<object>();
                                if (tuPhase.Options != null)
                                {
                                    for (int i = 0; i < tuPhase.Options.Length; i++)
                                    {
                                        var rawOpt = tuPhase.Options[i];
                                        if (rawOpt == null) continue;
                                        int? optCost = null;
                                        int? minSpendCost = null;
                                        bool allowsPartialOre = false;
                                        float? levelProgress = null;
                                        string kind = "unknown";
                                        string optName = "";
                                        string subTab = "";
                                        int? curLv = null;
                                        int? maxLv = null;
                                        int? remLim = null;

                                        var itemOpt = rawOpt.TryCast<Assets.Api.Client.ItemPurchaseTuneupOption>();
                                        if (itemOpt != null)
                                        {
                                            kind = "daily";
                                            allowsPartialOre = false;
                                            if (db != null && db.ItemsMaster != null && db.ItemsMaster.Contains(itemOpt.ItemMasterId))
                                                optName = db.ItemsMaster[itemOpt.ItemMasterId]?.Name ?? "";
                                            if (TryGetNullableLong(() => itemOpt.DailyLimitGroupId, out long dlgId))
                                            {
                                                if (limitByGroup.TryGetValue(dlgId, out int rem))
                                                    remLim = rem;
                                                if (groupNameById.TryGetValue(dlgId, out string gName))
                                                    subTab = gName ?? "";
                                            }
                                            bool capped = remLim.HasValue && remLim.Value <= 0;
                                            if (!capped && itemOpt.Cost > 0)
                                            {
                                                optCost = itemOpt.Cost;
                                                minSpendCost = itemOpt.Cost;
                                            }
                                        }
                                        else
                                        {
                                            var teOpt = rawOpt.TryCast<Assets.Api.Client.TypeEquipmentTuneUpOption>();
                                            var mbOpt = teOpt == null ? rawOpt.TryCast<Assets.Api.Client.MiningBonusTuneUpOption>() : null;
                                            var mzOpt = (teOpt == null && mbOpt == null) ? rawOpt.TryCast<Assets.Api.Client.MazeBonusTuneUpOption>() : null;

                                            if (teOpt != null)
                                            {
                                                kind = "type_gear";
                                                allowsPartialOre = true;
                                                curLv = teOpt.CurrentLevel;
                                                maxLv = teOpt.MaxLevel;
                                                levelProgress = teOpt.LevelProgress;
                                                if (db != null && db.TypeEquipmentsMaster != null && db.TypeEquipmentsMaster.Contains(teOpt.TypeEquipmentMasterId))
                                                {
                                                    var tm = db.TypeEquipmentsMaster[teOpt.TypeEquipmentMasterId];
                                                    if (tm != null)
                                                    {
                                                        optName = tm.Name ?? "";
                                                        subTab = tm.CharacterType.ToString();
                                                    }
                                                }
                                                if (maxLv <= 0 || curLv < maxLv)
                                                {
                                                    minSpendCost = 1;
                                                    if (teOpt.Costs != null && teOpt.Costs.Length > 0 && teOpt.Costs[0] > 0)
                                                        optCost = teOpt.Costs[0];
                                                }
                                            }
                                            else if (mbOpt != null)
                                            {
                                                kind = "mining";
                                                allowsPartialOre = true;
                                                curLv = mbOpt.CurrentLevel;
                                                maxLv = mbOpt.MaxLevel;
                                                levelProgress = mbOpt.LevelProgress;
                                                if (db != null && db.MiningBonusesMaster != null && db.MiningBonusesMaster.Contains(mbOpt.MiningBonusMasterId))
                                                {
                                                    var mm = db.MiningBonusesMaster[mbOpt.MiningBonusMasterId];
                                                    if (mm != null)
                                                    {
                                                        var itemName = mm.ItemMaster != null ? mm.ItemMaster.Name : mm.Type.ToString();
                                                        optName = $"Mining Rate ({itemName})";
                                                    }
                                                }
                                                if (maxLv <= 0 || curLv < maxLv)
                                                {
                                                    minSpendCost = 1;
                                                    if (mbOpt.Costs != null && mbOpt.Costs.Length > 0 && mbOpt.Costs[0] > 0)
                                                        optCost = mbOpt.Costs[0];
                                                }
                                            }
                                            else if (mzOpt != null)
                                            {
                                                kind = "artifact";
                                                allowsPartialOre = true;
                                                curLv = mzOpt.CurrentLevel;
                                                maxLv = mzOpt.MaxLevel;
                                                levelProgress = mzOpt.LevelProgress;
                                                if (db != null && db.MazeBonusesMaster != null && db.MazeBonusesMaster.Contains(mzOpt.MazeBonusMasterId))
                                                {
                                                    var bm = db.MazeBonusesMaster[mzOpt.MazeBonusMasterId];
                                                    if (bm != null)
                                                    {
                                                        optName = bm.Name ?? "";
                                                        if (TryGetNullableCharType(() => bm.CharacterType, out CharacterTypes bmCt))
                                                            subTab = bmCt.ToString();
                                                    }
                                                }
                                                if (maxLv <= 0 || curLv < maxLv)
                                                {
                                                    minSpendCost = 1;
                                                    if (mzOpt.Costs != null && mzOpt.Costs.Length > 0 && mzOpt.Costs[0] > 0)
                                                        optCost = mzOpt.Costs[0];
                                                    else if (TryGetNullableInt(() => mzOpt.FixedCost, out int fixedCost) && fixedCost > 0)
                                                        optCost = fixedCost;
                                                }
                                            }
                                        }

                                        optionEntries.Add(new
                                        {
                                            option_id = rawOpt.OptionId,
                                            kind,
                                            category = rawOpt.Category.ToString(),
                                            name = optName,
                                            sub_tab = subTab,
                                            current_level = curLv,
                                            max_level = maxLv,
                                            level_progress = levelProgress,
                                            allows_partial_ore = allowsPartialOre,
                                            min_spend_cost = minSpendCost,
                                            cost_x1 = optCost,
                                            remaining_limit = remLim
                                        });

                                        if (minSpendCost.HasValue)
                                        {
                                            if (!minOptCost.HasValue || minSpendCost.Value < minOptCost.Value)
                                                minOptCost = minSpendCost.Value;
                                            if (curOre >= minSpendCost.Value)
                                                affordableCount++;
                                        }
                                    }
                                }

                                tuneupPhase = new
                                {
                                    exchange_limits = limits,
                                    min_option_cost = minOptCost,
                                    affordable_count = affordableCount,
                                    options_count = optionsCount,
                                    options = optionEntries
                                };
                            }
                        }
                        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.tuneupPhase: " + ex.Message); }

                        try
                        {
                            var routePhase = st.PhaseData.TryCast<Assets.Api.Client.RouteSelectionPhaseData>();
                            if (routePhase != null && routePhase.Options != null)
                            {
                                var cardByOptionId = new Dictionary<int, (int? x, int? y, string path, bool isSelected, string cardName, bool isNextStep, int priority)>();
                                try
                                {
                                    var cards = UnityEngine.Object.FindObjectsOfType<Assets.GameUi.Maze.RouteSelection.Card.RouteMapCardComponent>(false);
                                    if (cards != null)
                                    {
                                        int screenW = Screen.width;
                                        int screenH = Screen.height;
                                        var corners = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<Vector3>(4);
                                        for (int c = 0; c < cards.Length; c++)
                                        {
                                            try
                                            {
                                                var card = cards[c];
                                                if (card == null || !card.gameObject.activeInHierarchy || card.Args == null || card.Args.WasSelected)
                                                    continue;
                                                var btn = card.Button;
                                                if (btn == null || !btn.gameObject.activeInHierarchy || !btn.isActiveAndEnabled || !btn.interactable)
                                                    continue;
                                                int optId = card.Args.OptionId;
                                                bool isSel = card.Args.IsSelect;
                                                bool isNextStep = card.Args.IsNextStep;
                                                int priority = (card.Args.Option != null ? 2 : 0) + (isNextStep ? 1 : 0);
                                                string cName = card.Args.Name ?? "";
                                                int? cx = null;
                                                int? cy = null;
                                                string bPath = BuildHierarchyPath(btn.transform, 4);
                                                var rt = btn.GetComponent<RectTransform>();
                                                if (rt != null)
                                                {
                                                    var canvas = btn.GetComponentInParent<Canvas>();
                                                    Camera cam = null;
                                                    if (canvas != null && canvas.renderMode != RenderMode.ScreenSpaceOverlay)
                                                        cam = canvas.worldCamera;

                                                    rt.GetWorldCorners(corners);
                                                    Vector3 mid = (corners[0] + corners[2]) * 0.5f;
                                                    Vector2 sp = RectTransformUtility.WorldToScreenPoint(cam, mid);
                                                    int px = Mathf.RoundToInt(sp.x);
                                                    int py = screenH - Mathf.RoundToInt(sp.y);
                                                    if (px >= 0 && py >= 0 && px <= screenW && py <= screenH)
                                                    {
                                                        cx = px;
                                                        cy = py;
                                                    }
                                                }
                                                if (!cardByOptionId.TryGetValue(optId, out var existingCard) || priority > existingCard.priority)
                                                {
                                                    cardByOptionId[optId] = (cx, cy, bPath, isSel, cName, isNextStep, priority);
                                                }
                                            }
                                            catch { }
                                        }
                                    }
                                }
                                catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.routePhase.cards: " + ex.Message); }

                                for (int i = 0; i < routePhase.Options.Length; i++)
                                {
                                    var opt = routePhase.Options[i];
                                    if (opt == null) continue;
                                    var rewards = new List<object>();
                                    try
                                    {
                                        if (opt.Rewards != null)
                                        {
                                            for (int j = 0; j < opt.Rewards.Length; j++)
                                            {
                                                var rw = opt.Rewards[j];
                                                if (rw == null) continue;
                                                string rwName = "";
                                                try
                                                {
                                                    if (db != null && db.MazeRelicsMaster != null && db.MazeRelicsMaster.Contains(rw.RelicMasterId))
                                                    {
                                                        var relicMaster = db.MazeRelicsMaster[rw.RelicMasterId];
                                                        var names = relicMaster?.Names;
                                                        if (names != null)
                                                        {
                                                            if (names.ContainsKey(rw.Rarity))
                                                                rwName = names[rw.Rarity] ?? "";
                                                            else if (names.ContainsKey(relicMaster.Rarity))
                                                                rwName = names[relicMaster.Rarity] ?? "";
                                                        }
                                                    }
                                                }
                                                catch { }
                                                rewards.Add(new
                                                {
                                                    relic_master_id = rw.RelicMasterId,
                                                    name = rwName,
                                                    rarity = rw.Rarity.ToString()
                                                });
                                            }
                                        }
                                    }
                                    catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.routePhase.rewards: " + ex.Message); }

                                    var relicOptions = new List<string>();
                                    try
                                    {
                                        if (opt.RelicOptions != null)
                                        {
                                            for (int j = 0; j < opt.RelicOptions.Length; j++)
                                            {
                                                relicOptions.Add(opt.RelicOptions[j].ToString());
                                            }
                                        }
                                    }
                                    catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.routePhase.relic_options: " + ex.Message); }

                                    bool cardFound = cardByOptionId.TryGetValue(opt.OptionId, out var cardInfo);
                                    routeOptions.Add(new
                                    {
                                        option_id = opt.OptionId,
                                        type = opt.Type.ToString(),
                                        description = opt.Description ?? "",
                                        ore_amount = TryGetNullableInt(() => opt.OreAmount, out int rOre) ? rOre : (int?)null,
                                        rewards,
                                        relic_options = relicOptions,
                                        x = cardFound ? cardInfo.x : (int?)null,
                                        y = cardFound ? cardInfo.y : (int?)null,
                                        button_path = cardFound ? cardInfo.path : null,
                                        is_selected = cardFound ? cardInfo.isSelected : (bool?)null,
                                        card_name = cardFound ? cardInfo.cardName : null,
                                        is_next_step = cardFound ? cardInfo.isNextStep : (bool?)null
                                    });
                                }
                            }
                        }
                        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.routePhase: " + ex.Message); }

                        try
                        {
                            var evPhase = st.PhaseData.TryCast<Assets.Api.Client.EncounterDecisionPhaseData>();
                            if (evPhase != null)
                            {
                                var evOpts = new List<object>();
                                if (evPhase.Options != null)
                                {
                                    for (int i = 0; i < evPhase.Options.Length; i++)
                                    {
                                        var o = evPhase.Options[i];
                                        if (o == null) continue;
                                        evOpts.Add(new
                                        {
                                            option_id = o.OptionId,
                                            text = o.Text ?? ""
                                        });
                                    }
                                }
                                eventDecision = new
                                {
                                    title = evPhase.Title ?? "",
                                    body = evPhase.Body ?? "",
                                    options = evOpts
                                };
                            }
                        }
                        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.eventPhase: " + ex.Message); }

                        try
                        {
                            var shopPhase = st.PhaseData.TryCast<Assets.Api.Client.ShopPhaseData>();
                            if (shopPhase != null && shopPhase.Options != null)
                            {
                                for (int i = 0; i < shopPhase.Options.Length; i++)
                                {
                                    var so = shopPhase.Options[i];
                                    if (so == null) continue;
                                    shopOptions.Add(new
                                    {
                                        option_id = so.OptionId,
                                        name = so.Name ?? "",
                                        description = so.Description ?? "",
                                        rarity = (int)so.Rarity,
                                        price = so.Price,
                                        price_discounted = TryGetNullableInt(() => so.PriceDiscounted, out int pd) ? pd : (int?)null,
                                        is_purchased = so.IsPurchased,
                                        category = so.Category.ToString()
                                    });
                                }
                            }
                        }
                        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.shopPhase: " + ex.Message); }

                        try
                        {
                            var itemSelPhase = st.PhaseData.TryCast<Assets.Api.Client.ItemSelectionPhaseData>();
                            if (itemSelPhase != null && itemSelPhase.Options != null)
                            {
                                for (int i = 0; i < itemSelPhase.Options.Length; i++)
                                {
                                    var io = itemSelPhase.Options[i];
                                    if (io == null) continue;
                                    itemSelectionOptions.Add(new
                                    {
                                        option_id = io.OptionId,
                                        name = io.Name ?? "",
                                        asset_id = io.AssetId ?? "",
                                        description = io.Description ?? "",
                                        rarity = io.Rarity.ToString(),
                                        rarity_rank = (int)io.Rarity
                                    });
                                }
                            }
                        }
                        catch (Exception ex) { Plugin.LogSource?.LogWarning("ReadStateJson.itemSelectionPhase: " + ex.Message); }
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.maze failed: " + ex.Message);
        }

        try
        {
            if (db != null && db.MazeBonuses != null && db.MazeBonuses.Items != null)
            {
                var bonuses = db.MazeBonuses.Items;
                for (int i = 0; i < bonuses.Count; i++)
                {
                    var mb = bonuses[i];
                    if (mb != null)
                        tuneupLevels[mb.MazeBonusMasterId] = mb.Level;
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.tuneup failed: " + ex.Message);
        }

        var locByMasterId = new Dictionary<long, Assets.Api.Client.Location>();
        try
        {
            if (db != null && db.Locations != null && db.Locations.Items != null)
            {
                var locs = db.Locations.Items;
                for (int i = 0; i < locs.Count; i++)
                {
                    var loc = locs[i];
                    if (loc != null)
                        locByMasterId[loc.LocationMasterId] = loc;
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogWarning("ReadStateJson.locations failed: " + ex.Message);
        }

        try
        {
            var simById = new Dictionary<long, Assets.Api.Client.Simulation>();
            if (db != null && db.Simulations != null && db.Simulations.Items != null)
            {
                var sims = db.Simulations.Items;
                for (int i = 0; i < sims.Count; i++)
                {
                    var sim = sims[i];
                    if (sim != null)
                        simById[sim.Id] = sim;
                }
            }

            if (db != null && db.SimulationsMaster != null && db.SimulationsMaster.Items != null)
            {
                var jstNow = DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(9));
                int todayFlag = jstNow.DayOfWeek switch
                {
                    DayOfWeek.Monday => (int)DayOfWeekFlags.Monday,
                    DayOfWeek.Tuesday => (int)DayOfWeekFlags.Tuesday,
                    DayOfWeek.Wednesday => (int)DayOfWeekFlags.Wednesday,
                    DayOfWeek.Thursday => (int)DayOfWeekFlags.Thursday,
                    DayOfWeek.Friday => (int)DayOfWeekFlags.Friday,
                    DayOfWeek.Saturday => (int)DayOfWeekFlags.Saturday,
                    DayOfWeek.Sunday => (int)DayOfWeekFlags.Sunday,
                    _ => 0
                };

                var masters = db.SimulationsMaster.Items;
                for (int i = 0; i < masters.Count; i++)
                {
                    try
                    {
                        var sm = masters[i];
                        if (sm == null)
                            continue;

                        bool hasAttr = TryGetNullableAttr(() => sm.Attribute, out CharacterAttributes smAttr);
                        string towerKey;
                        if (hasAttr && smAttr == CharacterAttributes.Aggressive)
                            towerKey = "aggressive";
                        else if (hasAttr && smAttr == CharacterAttributes.Smart)
                            towerKey = "smart";
                        else if (hasAttr && smAttr == CharacterAttributes.Shy)
                            towerKey = "shy";
                        else if (hasAttr && smAttr == CharacterAttributes.Cute)
                            towerKey = "cute";
                        else
                        {
                            string smNameLower = (sm.Name ?? "").Trim().ToLowerInvariant();
                            if (smNameLower.Contains("aggressive"))
                                towerKey = "aggressive";
                            else if (smNameLower.Contains("smart"))
                                towerKey = "smart";
                            else if (smNameLower.Contains("shy"))
                                towerKey = "shy";
                            else if (smNameLower.Contains("cute"))
                                towerKey = "cute";
                            else if (smNameLower.Contains("all") || !hasAttr)
                                towerKey = "all_attributes";
                            else
                                towerKey = smAttr.ToString().ToLowerInvariant();
                        }

                        LocationMaster lm = null;
                        try
                        {
                            if (db.LocationsMaster != null && db.LocationsMaster.Contains(sm.LocationMasterId))
                                lm = db.LocationsMaster[sm.LocationMasterId];
                        }
                        catch { }

                        locByMasterId.TryGetValue(sm.LocationMasterId, out var loc);
                        simById.TryGetValue(sm.Id, out var sim);

                        int dayFlags = lm != null ? (int)lm.DayOfWeekFlags : 0;
                        bool isOpenToday = (dayFlags == 0) || ((dayFlags & todayFlag) != 0);
                        int? dailyLimit = (lm != null && TryGetNullableInt(() => lm.DailyTryCount, out int dlVal)) ? dlVal : (int?)null;
                        int dailyUsed = loc != null ? loc.DailyTryCount : 0;
                        int? remaining = dailyLimit.HasValue ? Math.Max(0, dailyLimit.Value - dailyUsed) : (int?)null;
                        int clearedSeq = loc != null ? loc.ClearedSequence : 0;
                        int currentStage = loc != null ? (clearedSeq + 1) : (sim != null ? sim.CurrentStage : 1);

                        if (remaining.HasValue)
                            attemptsLeft[towerKey] = remaining.Value;

                        simTowers[towerKey] = new
                        {
                            simulation_id = sm.Id,
                            location_master_id = sm.LocationMasterId,
                            name = sm.Name,
                            current_stage = currentStage,
                            cleared_sequence = clearedSeq,
                            daily_try_limit = dailyLimit,
                            daily_try_used = dailyUsed,
                            attempts_left = remaining,
                            day_of_week_flags = dayFlags,
                            is_open_today = isOpenToday,
                            sequence_updated_at = loc != null ? SafeIsoDate(loc.SequenceUpdatedAt) : null
                        };
                    }
                    catch (Exception ex)
                    {
                        Plugin.LogSource?.LogWarning($"ReadStateJson.simulation master[{i}]: {ex.Message}");
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.simulation failed: " + ex.Message);
        }

        int doneCount = 0;
        int doingCount = 0;
        int unsetCount = 0;
        try
        {
            if (db != null && db.Volunteers != null && db.Volunteers.Items != null)
            {
                var nowUtc = DateTimeOffset.UtcNow;
                var volunteers = db.Volunteers.Items;
                for (int i = 0; i < volunteers.Count; i++)
                {
                    var v = volunteers[i];
                    if (v == null)
                        continue;
                    if (v.StartedAt == null || !v.StartedAt.HasValue)
                    {
                        unsetCount++;
                        continue;
                    }

                    int miningMinutes = 0;
                    if (db.VolunteersMaster != null && db.VolunteersMaster.Contains(v.VolunteerMasterId))
                    {
                        var vm = db.VolunteersMaster[v.VolunteerMasterId];
                        if (vm != null)
                            miningMinutes = vm.MiningMinutes;
                    }

                    string startedIso = SafeIsoDate(v.StartedAt.Value);
                    if (startedIso != null && DateTimeOffset.TryParse(startedIso, out var startedAt))
                    {
                        if (nowUtc >= startedAt.AddMinutes(miningMinutes))
                            doneCount++;
                        else
                            doingCount++;
                    }
                    else
                    {
                        doingCount++;
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.extracurricular failed: " + ex.Message);
        }

        int? miningLevel = null;
        int? miningPoint = null;
        int? miningTodaySkipCount = null;
        try
        {
            if (db != null && db.Minings != null && db.Minings.Items != null)
            {
                var minings = db.Minings.Items;
                for (int i = 0; i < minings.Count; i++)
                {
                    var m = minings[i];
                    if (m == null)
                        continue;
                    miningLevel = m.CurrentLevel;
                    miningPoint = m.Point;
                    miningTodaySkipCount = m.TodaySkipCount;
                    break;
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.mining failed: " + ex.Message);
        }

        long? activeTacticId = null;
        int? exAttemptsLeft = null;
        int? exDailyTryLimit = null;
        long? exBestDamage = null;
        float? exBestDamagePct = null;
        int? exFirstDifficultSeq = null;
        try
        {
            if (db != null)
            {
                var tacticIds = new HashSet<long>();
                if (db.Tactics != null && db.Tactics.Items != null)
                {
                    var tactics = db.Tactics.Items;
                    for (int i = 0; i < tactics.Count; i++)
                    {
                        var t = tactics[i];
                        if (t != null)
                            tacticIds.Add(t.TacticMasterId);
                    }
                }

                TacticMaster activeTm = null;
                if (db.TacticsMaster != null && db.TacticsMaster.Items != null)
                {
                    var nowUtc = DateTimeOffset.UtcNow;
                    var tMasters = db.TacticsMaster.Items;
                    for (int i = 0; i < tMasters.Count; i++)
                    {
                        var tm = tMasters[i];
                        if (tm == null)
                            continue;
                        bool inWindow =
                            DateTimeOffset.TryParse(tm.StartDate.ToString("o"), out var startDt) &&
                            DateTimeOffset.TryParse(tm.EndDate.ToString("o"), out var endDt) &&
                            nowUtc >= startDt && nowUtc <= endDt;
                        if (inWindow)
                        {
                            if (activeTm == null || tacticIds.Contains(tm.Id))
                                activeTm = tm;
                        }
                    }
                    if (activeTm == null)
                    {
                        for (int i = 0; i < tMasters.Count; i++)
                        {
                            var tm = tMasters[i];
                            if (tm != null && tacticIds.Contains(tm.Id))
                            {
                                activeTm = tm;
                                break;
                            }
                        }
                    }
                }

                if (activeTm != null)
                {
                    activeTacticId = activeTm.Id;
                }
                else if (db.Tactics != null && db.Tactics.Items != null && db.Tactics.Items.Count > 0)
                {
                    var firstT = db.Tactics.Items[0];
                    if (firstT != null)
                        activeTacticId = firstT.TacticMasterId;
                }

                LocationMaster exLm = null;
                if (activeTm != null && db.LocationsMaster != null && db.LocationsMaster.Contains(activeTm.LocationMasterId))
                {
                    exLm = db.LocationsMaster[activeTm.LocationMasterId];
                }
                else if (db.LocationsMaster != null && db.LocationsMaster.Items != null)
                {
                    var allLms = db.LocationsMaster.Items;
                    for (int i = 0; i < allLms.Count; i++)
                    {
                        var candidate = allLms[i];
                        if (candidate != null && candidate.Type == LocationTypes.SchoolTactic)
                        {
                            exLm = candidate;
                            break;
                        }
                    }
                }

                if (exLm != null)
                {
                    exDailyTryLimit = TryGetNullableInt(() => exLm.DailyTryCount, out int exDlVal) ? exDlVal : (int?)null;
                    int exDailyUsed = 0;
                    if (db.Locations != null && db.Locations.Items != null)
                    {
                        var locs = db.Locations.Items;
                        for (int i = 0; i < locs.Count; i++)
                        {
                            var loc = locs[i];
                            if (loc != null && loc.LocationMasterId == exLm.Id)
                            {
                                exDailyUsed = loc.DailyTryCount;
                                break;
                            }
                        }
                    }
                    exAttemptsLeft = exDailyTryLimit.HasValue
                        ? Math.Max(0, exDailyTryLimit.Value - exDailyUsed)
                        : (int?)null;
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.exercises.tactics failed: " + ex.Message);
        }

        try
        {
            if (db != null && db.TacticDayResults != null && db.TacticDayResults.Items != null)
            {
                var dayResults = db.TacticDayResults.Items;
                DateTimeOffset bestAt = DateTimeOffset.MinValue;
                for (int i = 0; i < dayResults.Count; i++)
                {
                    var tdr = dayResults[i];
                    if (tdr == null)
                        continue;
                    string recvIso = SafeIsoDate(tdr.LastReceivedAt);
                    if (recvIso != null && DateTimeOffset.TryParse(recvIso, out var recvAt))
                    {
                        if (recvAt >= bestAt)
                        {
                            bestAt = recvAt;
                            exFirstDifficultSeq = TryGetNullableInt(() => tdr.FirstDifficultSequence, out int fds)
                                ? fds
                                : (int?)null;
                        }
                    }
                    else if (!exFirstDifficultSeq.HasValue && TryGetNullableInt(() => tdr.FirstDifficultSequence, out int fds))
                    {
                        exFirstDifficultSeq = fds;
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.exercises.day_results failed: " + ex.Message);
        }

        try
        {
            if (db != null && db.TacticStageResults != null && db.TacticStageResults.Items != null)
            {
                var stageResults = db.TacticStageResults.Items;
                for (int i = 0; i < stageResults.Count; i++)
                {
                    var tsr = stageResults[i];
                    if (tsr == null)
                        continue;
                    if (activeTacticId.HasValue && tsr.TacticMasterId != activeTacticId.Value)
                        continue;
                    if (!exBestDamage.HasValue || tsr.Damage > exBestDamage.Value)
                        exBestDamage = tsr.Damage;
                    if (!exBestDamagePct.HasValue || tsr.DamagePercent > exBestDamagePct.Value)
                        exBestDamagePct = tsr.DamagePercent;
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.exercises.stage_results failed: " + ex.Message);
        }

        var mainQuestState = new Dictionary<string, object>();
        try
        {
            if (db != null && db.LocationsMaster != null && db.LocationsMaster.Items != null)
            {
                var nodesByMasterId = new Dictionary<long, List<LocationNodeMaster>>();
                var nodeById = new Dictionary<long, LocationNodeMaster>();
                if (db.LocationNodesMaster != null && db.LocationNodesMaster.Items != null)
                {
                    var allNodes = db.LocationNodesMaster.Items;
                    for (int i = 0; i < allNodes.Count; i++)
                    {
                        var node = allNodes[i];
                        if (node == null)
                            continue;
                        nodeById[node.Id] = node;
                        if (!nodesByMasterId.TryGetValue(node.LocationMasterId, out var list))
                        {
                            list = new List<LocationNodeMaster>();
                            nodesByMasterId[node.LocationMasterId] = list;
                        }
                        list.Add(node);
                    }
                }

                var normalMasters = new List<LocationMaster>();
                var hardMasters = new List<LocationMaster>();
                var allLms = db.LocationsMaster.Items;
                for (int i = 0; i < allLms.Count; i++)
                {
                    var lm = allLms[i];
                    if (lm == null)
                        continue;
                    if (lm.Type == LocationTypes.Normal)
                        normalMasters.Add(lm);
                    else if (lm.Type == LocationTypes.Hard)
                        hardMasters.Add(lm);
                }

                static int CompareLm(LocationMaster a, LocationMaster b)
                {
                    int c = a.Order.CompareTo(b.Order);
                    return c != 0 ? c : a.Id.CompareTo(b.Id);
                }
                normalMasters.Sort(CompareLm);
                hardMasters.Sort(CompareLm);

                var nowUtc = DateTimeOffset.UtcNow;

                object BuildDifficultySummary(List<LocationMaster> masters)
                {
                    if (masters.Count == 0)
                        return null;

                    LocationMaster selectedLm = null;
                    Assets.Api.Client.Location selectedLoc = null;
                    List<LocationNodeMaster> selectedNodes = null;
                    int selectedClearedSeq = 0;
                    int selectedMaxSeq = 0;
                    LocationNodeMaster selectedNextNode = null;

                    for (int m = 0; m < masters.Count; m++)
                    {
                        var lm = masters[m];
                        locByMasterId.TryGetValue(lm.Id, out var loc);
                        int clearedSeq = loc != null ? loc.ClearedSequence : 0;
                        nodesByMasterId.TryGetValue(lm.Id, out var nodes);
                        int maxSeq = 0;
                        LocationNodeMaster nextNode = null;

                        if (nodes != null)
                        {
                            for (int j = 0; j < nodes.Count; j++)
                            {
                                var n = nodes[j];
                                if (n.Sequence > maxSeq)
                                    maxSeq = n.Sequence;
                                if (n.Sequence > clearedSeq)
                                {
                                    if (nextNode == null
                                        || n.Sequence < nextNode.Sequence
                                        || (n.Sequence == nextNode.Sequence && n.Order < nextNode.Order)
                                        || (n.Sequence == nextNode.Sequence && n.Order == nextNode.Order && n.Id < nextNode.Id))
                                    {
                                        nextNode = n;
                                    }
                                }
                            }
                        }

                        selectedLm = lm;
                        selectedLoc = loc;
                        selectedNodes = nodes;
                        selectedClearedSeq = clearedSeq;
                        selectedMaxSeq = maxSeq;
                        selectedNextNode = nextNode;

                        if (nextNode != null)
                            break;
                    }

                    if (selectedLm == null)
                        return null;

                    string nextKind = "none";
                    if (selectedNextNode != null)
                    {
                        if (TryGetNullableLong(() => selectedNextNode.QuestMasterId, out _))
                            nextKind = "battle";
                        else if (TryGetNullableLong(() => selectedNextNode.EpisodeMasterId, out _))
                            nextKind = "scenario";
                        else if (TryGetNullableLong(() => selectedNextNode.MazeMasterId, out _))
                            nextKind = "maze_gate";
                        else
                            nextKind = "unknown";
                    }

                    bool isOpen = false;
                    if (selectedNextNode != null)
                    {
                        bool openOk = !TryGetNullableDateTimeOffset(() => selectedNextNode.OpenDate, out var openDt) || openDt <= nowUtc;
                        bool unlockOk = !TryGetNullableDateTimeOffset(() => selectedNextNode.UnlockDate, out var unlockDt) || unlockDt <= nowUtc;
                        bool closeOk = !TryGetNullableDateTimeOffset(() => selectedNextNode.CloseDate, out var closeDt) || closeDt > nowUtc;
                        isOpen = openOk && unlockOk && closeOk;
                    }

                    bool isLockedByPrev = false;
                    if (selectedNextNode != null
                        && TryGetNullableLong(() => selectedNextNode.PreviousNodeId, out long prevNodeId)
                        && nodeById.TryGetValue(prevNodeId, out var prevNode))
                    {
                        locByMasterId.TryGetValue(prevNode.LocationMasterId, out var prevLoc);
                        int prevCleared = prevLoc != null ? prevLoc.ClearedSequence : 0;
                        isLockedByPrev = prevCleared < prevNode.Sequence;
                    }

                    bool isClearedAll = selectedNextNode == null;
                    bool playable = selectedNextNode != null
                        && isOpen
                        && !isLockedByPrev
                        && (nextKind == "battle" || nextKind == "scenario");

                    return new
                    {
                        location_master_id = selectedLm.Id,
                        name = selectedLm.Name ?? "",
                        cleared_sequence = selectedClearedSeq,
                        max_sequence = selectedMaxSeq,
                        total_nodes = selectedNodes != null ? selectedNodes.Count : 0,
                        next_sequence = selectedNextNode != null ? selectedNextNode.Sequence : (int?)null,
                        next_node_id = selectedNextNode != null ? selectedNextNode.Id : (long?)null,
                        next_node_name = selectedNextNode != null ? (selectedNextNode.Name ?? "") : null,
                        next_route_name = selectedNextNode != null ? (selectedNextNode.RouteName ?? "") : null,
                        next_node_kind = nextKind,
                        is_open = isOpen,
                        is_locked_by_previous = isLockedByPrev,
                        is_cleared_all = isClearedAll,
                        playable,
                        sequence_updated_at = selectedLoc != null ? SafeIsoDate(selectedLoc.SequenceUpdatedAt) : null
                    };
                }

                var normalSummary = BuildDifficultySummary(normalMasters);
                if (normalSummary != null)
                    mainQuestState["normal"] = normalSummary;

                var hardSummary = BuildDifficultySummary(hardMasters);
                if (hardSummary != null)
                    mainQuestState["hard"] = hardSummary;
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadStateJson.main_quest failed: " + ex.Message);
        }

        return JsonSerializer.Serialize(new
        {
            ok = true,
            memory_db_ready = dbReady,
            active_screen = activeScreen,
            in_battle = inBattle,
            last_battle_outcome = Plugin.LastBattleOutcome,
            last_battle_type = Plugin.LastBattleType,
            nav = ReadGameNavigatorObject(activeScreen),
            maze = new
            {
                area,
                lobby_area = Plugin.LiveLobbyArea > 0 ? Plugin.LiveLobbyArea : (int?)null,
                progress,
                phase = mazePhase,
                ore,
                relic_ids = relicIds,
                offered_relics = offeredRelics,
                route_options = routeOptions,
                event_decision = eventDecision,
                shop_options = shopOptions,
                item_selection = itemSelectionOptions,
                tuneup_levels = tuneupLevels,
                tuneup_phase = tuneupPhase,
                tuneup_store = tuneupStore,
                min_hp_pct = minHpPct,
                avg_hp_pct = avgHpPct,
                alive_count = aliveCount,
                squad_hp_pcts = squadHpPcts
            },
            simulation = new
            {
                attempts_left = attemptsLeft,
                towers = simTowers
            },
            extracurricular = new
            {
                done_count = doneCount,
                doing_count = doingCount,
                unset_count = unsetCount
            },
            mining = new
            {
                current_level = miningLevel,
                point = miningPoint,
                today_skip_count = miningTodaySkipCount
            },
            exercises = new
            {
                active_tactic_id = activeTacticId,
                attempts_left = exAttemptsLeft,
                daily_try_limit = exDailyTryLimit,
                best_damage = exBestDamage,
                best_damage_pct = exBestDamagePct,
                first_difficult_sequence = exFirstDifficultSeq
            },
            main_quest = mainQuestState
        });
    }

    private static readonly Regex RichTextTagRx = new Regex("<[^>]+>", RegexOptions.Compiled);

    private static string ReadUiJson()
    {
        string activeScreen = null;
        try
        {
            var scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            if (scene.IsValid())
                activeScreen = scene.name;
        }
        catch { }

        int screenW = Screen.width;
        int screenH = Screen.height;

        var canvasPairs = new List<KeyValuePair<string, int>>();
        try
        {
            var canvases = UnityEngine.Object.FindObjectsOfType<Canvas>(false);
            if (canvases != null)
            {
                for (int i = 0; i < canvases.Length; i++)
                {
                    var c = canvases[i];
                    if (c == null || !c.isActiveAndEnabled || !c.isRootCanvas)
                        continue;
                    canvasPairs.Add(new KeyValuePair<string, int>(c.name, c.sortingOrder));
                }
                for (int i = 0; i < canvasPairs.Count - 1; i++)
                {
                    for (int j = i + 1; j < canvasPairs.Count; j++)
                    {
                        if (canvasPairs[j].Value > canvasPairs[i].Value)
                        {
                            var tmp = canvasPairs[i];
                            canvasPairs[i] = canvasPairs[j];
                            canvasPairs[j] = tmp;
                        }
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadUiJson.canvases failed: " + ex.Message);
        }

        var canvasOut = new List<object>();
        for (int i = 0; i < canvasPairs.Count; i++)
            canvasOut.Add(new { name = canvasPairs[i].Key, sorting_order = canvasPairs[i].Value });

        bool hasResultNav = false;
        var buttonsOut = new List<object>();
        try
        {
            var btns = UnityEngine.Object.FindObjectsOfType<Button>(false);
            var corners = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<Vector3>(4);
            if (btns != null)
            {
                for (int i = 0; i < btns.Length && buttonsOut.Count < 120; i++)
                {
                    try
                    {
                        var btn = btns[i];
                        if (btn == null || !btn.gameObject.activeInHierarchy || !btn.isActiveAndEnabled || !btn.interactable)
                            continue;

                        var rt = btn.GetComponent<RectTransform>();
                        if (rt == null)
                            continue;

                        var canvas = btn.GetComponentInParent<Canvas>();
                        int canvasOrder = canvas != null
                            ? (canvas.rootCanvas != null ? canvas.rootCanvas.sortingOrder : canvas.sortingOrder)
                            : 0;
                        Camera cam = null;
                        if (canvas != null && canvas.renderMode != RenderMode.ScreenSpaceOverlay)
                            cam = canvas.worldCamera;

                        rt.GetWorldCorners(corners);
                        Vector3 mid = (corners[0] + corners[2]) * 0.5f;
                        Vector2 sp = RectTransformUtility.WorldToScreenPoint(cam, mid);
                        int px = Mathf.RoundToInt(sp.x);
                        int py = screenH - Mathf.RoundToInt(sp.y);
                        if (px < 0 || py < 0 || px > screenW || py > screenH)
                            continue;

                        string txt = ExtractButtonText(btn.gameObject);
                        string hPath = BuildHierarchyPath(btn.transform, 4);
                        if (!hasResultNav && hPath != null && hPath.IndexOf("Result Navigation", StringComparison.OrdinalIgnoreCase) >= 0)
                            hasResultNav = true;
                        buttonsOut.Add(new
                        {
                            name = btn.gameObject.name,
                            path = hPath,
                            text = txt,
                            x = px,
                            y = py,
                            canvas_order = canvasOrder,
                            interactable = true
                        });
                    }
                    catch { }
                }
            }
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("ReadUiJson.buttons failed: " + ex.Message);
        }

        if (!hasResultNav)
        {
            try
            {
                var rns = UnityEngine.Object.FindObjectsOfType<Assets.Battle.Hud.ResultNavigation>(false);
                if (rns != null)
                {
                    for (int i = 0; i < rns.Length; i++)
                    {
                        var rn = rns[i];
                        if (rn != null && rn.gameObject != null && rn.gameObject.activeInHierarchy && rn.isActiveAndEnabled)
                        {
                            hasResultNav = true;
                            break;
                        }
                    }
                }
            }
            catch { }
        }

        return JsonSerializer.Serialize(new
        {
            ok = true,
            active_screen = activeScreen,
            screen_width = screenW,
            screen_height = screenH,
            nav = ReadGameNavigatorObject(activeScreen),
            has_result_nav = hasResultNav,
            canvases = canvasOut,
            buttons = buttonsOut
        });
    }

    private static Type _cachedGameNavType;
    private static MemberInfo _uiStackMember;
    private static MemberInfo _windowStackMember;
    private static MemberInfo _opInProcessMember;

    private static MemberInfo FindStaticMember(Type type, string name)
    {
        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
        var prop = type.GetProperty(name, flags);
        if (prop != null)
            return prop;
        return type.GetField(name, flags);
    }

    private static object ReadStaticMemberValue(MemberInfo member)
    {
        if (member is PropertyInfo prop)
            return prop.GetValue(null);
        if (member is FieldInfo field)
            return field.GetValue(null);
        return null;
    }

    private static object ReadInstanceMemberValue(object obj, string name)
    {
        if (obj == null)
            return null;
        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        var t = obj.GetType();
        var prop = t.GetProperty(name, flags);
        if (prop != null)
            return prop.GetValue(obj);
        var field = t.GetField(name, flags);
        if (field != null)
            return field.GetValue(obj);
        return null;
    }

    private static List<object> ReadStackBottomToTop(object stackObj)
    {
        var items = new List<object>();
        if (stackObj == null)
            return items;

        var st = stackObj.GetType();
        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;

        int? sizeVal = null;
        var sizeProp = st.GetProperty("_size", flags) ?? st.GetProperty("Count", flags);
        if (sizeProp != null && sizeProp.GetValue(stackObj) is int sInt)
            sizeVal = sInt;
        else
        {
            var sizeField = st.GetField("_size", flags);
            if (sizeField != null && sizeField.GetValue(stackObj) is int fInt)
                sizeVal = fInt;
        }

        if (sizeVal.HasValue && sizeVal.Value <= 0)
            return items;

        // Il2CppSystem.Collections.Generic.Stack<T> exposes _array (bottom..top) and _size
        // without implementing System.Collections.IEnumerable or ToArray().
        object arrObj = null;
        var arrProp = st.GetProperty("_array", flags);
        if (arrProp != null)
            arrObj = arrProp.GetValue(stackObj);
        else
        {
            var arrField = st.GetField("_array", flags);
            if (arrField != null)
                arrObj = arrField.GetValue(stackObj);
        }

        if (arrObj is System.Collections.IEnumerable arrEnum && sizeVal.HasValue)
        {
            int limit = sizeVal.Value;
            int idx = 0;
            foreach (var elem in arrEnum)
            {
                if (idx >= limit)
                    break;
                items.Add(elem);
                idx++;
            }
            return items;
        }

        var toArrayMethod = st.GetMethod("ToArray", flags, null, Type.EmptyTypes, null);
        if (toArrayMethod != null)
        {
            if (toArrayMethod.Invoke(stackObj, null) is System.Collections.IEnumerable arr)
            {
                foreach (var elem in arr)
                    items.Add(elem);
                items.Reverse();
                return items;
            }
        }

        var getEnumMethod = st.GetMethod("GetEnumerator", flags, null, Type.EmptyTypes, null);
        if (getEnumMethod != null)
        {
            var enumerator = getEnumMethod.Invoke(stackObj, null);
            if (enumerator != null)
            {
                var et = enumerator.GetType();
                var moveNext = et.GetMethod("MoveNext", flags, null, Type.EmptyTypes, null);
                var currentProp = et.GetProperty("Current", flags);
                var dispose = et.GetMethod("Dispose", flags, null, Type.EmptyTypes, null);
                try
                {
                    if (moveNext != null && currentProp != null)
                    {
                        while (moveNext.Invoke(enumerator, null) is bool hasNext && hasNext)
                            items.Add(currentProp.GetValue(enumerator));
                        items.Reverse();
                        return items;
                    }
                }
                finally
                {
                    try { dispose?.Invoke(enumerator, null); } catch { }
                }
            }
        }

        if (stackObj is System.Collections.IEnumerable ie)
        {
            foreach (var elem in ie)
                items.Add(elem);
            items.Reverse();
        }

        return items;
    }

    private static bool TryReadNavDescription(object descObj, out string navType, out string navKey, out string navScene)
    {
        navType = null;
        navKey = null;
        navScene = null;
        if (descObj == null)
            return false;

        navType = ReadInstanceMemberValue(descObj, "Type")?.ToString() ?? "Undefined";
        navKey = ReadInstanceMemberValue(descObj, "Key") as string ?? "";
        string rawScene = ReadInstanceMemberValue(descObj, "SceneInstanceName") as string;
        navScene = string.IsNullOrEmpty(rawScene) ? null : rawScene;
        return true;
    }

    private static object ReadGameNavigatorObject(string activeScreen)
    {
        try
        {
            if (_cachedGameNavType == null)
            {
                var asms = AppDomain.CurrentDomain.GetAssemblies();
                for (int i = 0; i < asms.Length; i++)
                {
                    var t = asms[i].GetType("Assets.UiComponentSystem.Runtime.GameNavigator", false);
                    if (t != null)
                    {
                        _cachedGameNavType = t;
                        _uiStackMember = FindStaticMember(t, "uiStack");
                        _windowStackMember = FindStaticMember(t, "windowStack");
                        _opInProcessMember = FindStaticMember(t, "operationInProcess");
                        break;
                    }
                }
            }

            if (_cachedGameNavType == null || (_uiStackMember == null && _windowStackMember == null))
                return null;

            bool inTransition = _opInProcessMember != null
                && ReadStaticMemberValue(_opInProcessMember) is bool b && b;

            var uiStackOut = new List<object>();
            string topUiKey = null;
            var uiStackObj = _uiStackMember != null ? ReadStaticMemberValue(_uiStackMember) : null;
            var uiTuples = ReadStackBottomToTop(uiStackObj);
            for (int i = 0; i < uiTuples.Count; i++)
            {
                var tupleObj = uiTuples[i];
                if (tupleObj == null)
                    continue;

                var sceneDesc = ReadInstanceMemberValue(tupleObj, "Item1");
                if (TryReadNavDescription(sceneDesc, out string sType, out string sKey, out string sScene))
                {
                    uiStackOut.Add(new { type = sType, key = sKey, scene = sScene });
                    if (!string.IsNullOrEmpty(sKey))
                        topUiKey = sKey;
                }

                var sceneStackObj = ReadInstanceMemberValue(tupleObj, "Item2");
                var compDescs = ReadStackBottomToTop(sceneStackObj);
                for (int j = 0; j < compDescs.Count; j++)
                {
                    if (TryReadNavDescription(compDescs[j], out string cType, out string cKey, out string cScene))
                    {
                        uiStackOut.Add(new { type = cType, key = cKey, scene = cScene });
                        if (!string.IsNullOrEmpty(cKey))
                            topUiKey = cKey;
                    }
                }
            }

            var windowStackOut = new List<object>();
            string activeWindow = null;
            var windowStackObj = _windowStackMember != null ? ReadStaticMemberValue(_windowStackMember) : null;
            var winDescs = ReadStackBottomToTop(windowStackObj);
            for (int i = 0; i < winDescs.Count; i++)
            {
                if (TryReadNavDescription(winDescs[i], out string wType, out string wKey, out string _))
                {
                    windowStackOut.Add(new { type = wType, key = wKey });
                    if (!string.IsNullOrEmpty(wKey))
                        activeWindow = wKey;
                }
            }

            string activeNode = !string.IsNullOrEmpty(activeWindow)
                ? activeWindow
                : (!string.IsNullOrEmpty(topUiKey) ? topUiKey : activeScreen);

            return new
            {
                in_transition = inTransition,
                active_node = activeNode,
                active_window = activeWindow,
                ui_stack = uiStackOut,
                window_stack = windowStackOut
            };
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogWarning("ReadGameNavigatorObject failed: " + ex.Message);
            return null;
        }
    }

    private static string ExtractButtonText(GameObject go)
    {
        try
        {
            var tmps = go.GetComponentsInChildren<TMP_Text>(false);
            if (tmps != null)
            {
                for (int i = 0; i < tmps.Length; i++)
                {
                    if (tmps[i] == null || string.IsNullOrWhiteSpace(tmps[i].text))
                        continue;
                    string cleaned = RichTextTagRx.Replace(tmps[i].text, "").Trim();
                    if (!string.IsNullOrEmpty(cleaned))
                        return cleaned;
                }
            }
            var uiTexts = go.GetComponentsInChildren<Text>(false);
            if (uiTexts != null)
            {
                for (int i = 0; i < uiTexts.Length; i++)
                {
                    if (uiTexts[i] == null || string.IsNullOrWhiteSpace(uiTexts[i].text))
                        continue;
                    string cleaned = RichTextTagRx.Replace(uiTexts[i].text, "").Trim();
                    if (!string.IsNullOrEmpty(cleaned))
                        return cleaned;
                }
            }
        }
        catch { }
        return "";
    }

    private static string BuildHierarchyPath(Transform tr, int maxSegments)
    {
        var parts = new List<string>();
        var cur = tr;
        while (cur != null && parts.Count < maxSegments)
        {
            parts.Add(cur.name);
            cur = cur.parent;
        }
        parts.Reverse();
        return string.Join("/", parts);
    }

    private static bool HasActiveSkipButton()
    {
        try
        {
            var btns = UnityEngine.Object.FindObjectsOfType<Button>(false);
            if (btns == null)
                return false;

            for (int i = 0; i < btns.Length; i++)
            {
                try
                {
                    var btn = btns[i];
                    if (btn == null || !btn.gameObject.activeInHierarchy || !btn.isActiveAndEnabled)
                        continue;

                    string goName = btn.gameObject.name ?? "";
                    if (string.Equals(goName, "Skip Button", StringComparison.OrdinalIgnoreCase))
                        return true;

                    string hPath = BuildHierarchyPath(btn.transform, 4);
                    if (hPath.EndsWith("Navigation HUD/Skip Button", StringComparison.OrdinalIgnoreCase))
                        return true;

                    string txt = ExtractButtonText(btn.gameObject);
                    if (string.Equals(txt, "SKIP", StringComparison.OrdinalIgnoreCase))
                        return true;
                }
                catch { }
            }
        }
        catch { }

        return false;
    }

    private static string InvokeBattleSkipJson()
    {
        try
        {
            if (Plugin.LastBattleOutcome != null)
                return JsonSerializer.Serialize(new { ok = true, skipped = false, reason = "Battle already finished" });

            if (Plugin.BattleSkipFired)
                return JsonSerializer.Serialize(new { ok = true, skipped = false, reason = "Skip already triggered for current battle" });

            if (!Plugin.BattleSkipArmed || !HasActiveSkipButton())
                return JsonSerializer.Serialize(new { ok = true, skipped = false, reason = "Battle HUD skip button not ready yet" });

            if (Plugin.BypassSkipLock && Plugin.LiveHudOverseer != null && Plugin.SetSkipAvailMethod != null)
            {
                Plugin.SetSkipAvailMethod.Invoke(Plugin.LiveHudOverseer, new object[] { true });
            }

            if (Plugin.LiveHudOverseer != null && Plugin.ProcessSkipClickMethod != null)
            {
                Plugin.ProcessSkipClickMethod.Invoke(Plugin.LiveHudOverseer, null);
                Plugin.BattleSkipFired = true;
                return JsonSerializer.Serialize(new { ok = true, skipped = true, reason = "HudOverseer.ProcessSkipButtonClick invoked" });
            }

            if (Plugin.LiveBattleController != null && Plugin.HandleSkipMethod != null)
            {
                Plugin.HandleSkipMethod.Invoke(Plugin.LiveBattleController, null);
                Plugin.BattleSkipFired = true;
                return JsonSerializer.Serialize(new { ok = true, skipped = true, reason = "BattleController.HandleSkipAction invoked" });
            }

            return JsonSerializer.Serialize(new { ok = true, skipped = false, reason = "Not in active battle" });
        }
        catch (Exception ex)
        {
            Plugin.LogSource?.LogError("InvokeBattleSkipJson failed: " + ex);
            return JsonSerializer.Serialize(new { ok = false, skipped = false, reason = ex.Message });
        }
    }
}

internal static class BattlePatches
{
    [HarmonyPostfix]
    public static void BattleCapturePostfix(object __instance)
    {
        if (__instance != null)
        {
            Plugin.LiveBattleController = __instance;
            Plugin.LastBattleOutcome = null;
            Plugin.LastBattleType = null;
            Plugin.BattleSkipFired = false;
        }
    }

    [HarmonyPostfix]
    public static void HudInitPostfix(object __instance)
    {
        if (__instance != null)
        {
            Plugin.LiveHudOverseer = __instance;
            Plugin.LastBattleOutcome = null;
            Plugin.LastBattleType = null;
            Plugin.BattleSkipArmed = false;
            Plugin.BattleSkipFired = false;
        }
    }

    [HarmonyPostfix]
    public static void HudDisposePostfix()
    {
        Plugin.LiveHudOverseer = null;
        Plugin.LiveBattleController = null;
        Plugin.BattleSkipArmed = false;
        Plugin.BattleSkipFired = false;
    }

    [HarmonyPostfix]
    public static void ResultBackgroundShowPostfix(Assets.Api.Client.BattleOutcome __0, Assets.GameUi.BattleArguments.BattleTypes __1)
    {
        try
        {
            Plugin.LastBattleOutcome = __0.ToString();
            Plugin.LastBattleType = __1.ToString();
            Plugin.LiveBattleController = null;
            Plugin.LiveHudOverseer = null;
            Plugin.BattleSkipArmed = false;
            Plugin.BattleSkipFired = false;
        }
        catch { }
    }

    [HarmonyPrefix]
    public static void SetSkipAvaiabilityPrefix(ref bool __0)
    {
        Plugin.BattleSkipArmed = true;
        if (Plugin.BypassSkipLock)
            __0 = true;
    }
}

internal static class TuneUpStorePatches
{
    [HarmonyPostfix]
    public static void RefreshPostfix(object __instance)
    {
        if (__instance != null)
            Plugin.LiveTuneUpController = __instance;
    }

    [HarmonyPostfix]
    public static void ClearPostfix()
    {
        Plugin.LiveTuneUpController = null;
    }
}

internal static class MemoryDbPatches
{
    [HarmonyPostfix]
    public static void CapturePostfix(MemoryDB __instance)
    {
        Plugin.CaptureMemoryDb(__instance);
    }
}

internal static class MazeStatePatches
{
    [HarmonyPostfix]
    public static void CapturePostfix(MazeStateService __instance)
    {
        if (__instance != null)
            Plugin.LiveMazeStateService = __instance;
    }
}

internal static class MazeTopPatches
{
    [HarmonyPostfix]
    public static void RefreshLevelModelPostfix(int __0)
    {
        try
        {
            if (__0 > 0)
                Plugin.LiveLobbyArea = __0;
        }
        catch { }
    }
}
