using System;
using System.IO;
using System.Linq;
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

        [Serializable]
        private sealed class Package
        {
            public string name;
            public string path;
        }

        [Serializable]
        private sealed class Inventory
        {
            public Package[] packages;
        }

        private static AddAndRemoveRequest install;
        private static ListRequest list;

        public static void Run()
        {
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
            if (list == null)
                list = Client.List(true, true);
            if (!list.IsCompleted)
                return;
            if (list.Status != StatusCode.Success)
            {
                Fail(list.Error);
                return;
            }
            var inventory = new Inventory
            {
                packages = list.Result.Select(x => new Package { name = x.name, path = x.resolvedPath }).ToArray()
            };
            File.WriteAllText("riseon-package-list.json", JsonUtility.ToJson(inventory));
            EditorApplication.Exit(0);
        }

        private static void Fail(UnityEditor.PackageManager.Error error)
        {
            Debug.LogError("Unable to prepare the Unity API Updater package inventory: " + error.message);
            EditorApplication.Exit(1);
        }
    }
}