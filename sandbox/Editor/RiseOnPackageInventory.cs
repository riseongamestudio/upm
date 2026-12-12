using System;
using System.IO;
using UnityEditor;
using UnityEditor.PackageManager;
using UnityEditor.PackageManager.Requests;
using UnityEngine;

namespace RiseOn.Sandbox
{
    public static class RiseOnPackageInventory
    {
        [Serializable]
        private sealed class Plan
        {
            public string[] selectors;
        }

        private static AddAndRemoveRequest install;

        public static void Run()
        {
            var searchSettings = "UserSettings/Search.settings";
            if (File.Exists(searchSettings))
                global::UnityEngine.Debug.Log("[RiseOn package resolve] Search.settings: " + File.ReadAllText(searchSettings).Replace("\r", "").Replace("\n", ""));
            // This project has no imported package code. Keep import and domain
            // reload suspended until the disposable Editor process exits.
            AssetDatabase.StartAssetEditing();
            EditorApplication.LockReloadAssemblies();
            var plan = JsonUtility.FromJson<Plan>(File.ReadAllText("riseon-package-plan.json"));
            install = Client.AddAndRemove(plan.selectors);
            EditorApplication.update += Poll;
        }

        private static void Poll()
        {
            if (!install.IsCompleted)
                return;
            if (install.Status != StatusCode.Success)
            {
                Fail(install.Error);
                return;
            }
            EditorApplication.Exit(0);
        }

        private static void Fail(UnityEditor.PackageManager.Error error)
        {
            global::UnityEngine.Debug.LogError("Unable to prepare the Unity API Updater package inventory: " + error.message);
            EditorApplication.Exit(1);
        }
    }
}