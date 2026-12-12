using System.IO;
using NUnit.Framework;

namespace ExplicitBatchFixture {
    public class Shared {
        [Test] public void Normal() { Assert.Pass(); }
        [Test, Explicit("Isolated fault canary; never run in a shared process")]
        public void ProcessFaultCanary() {
            File.AppendAllText("explicit-canary-ran.txt", "method");
            Assert.Fail("Shared selector executed Explicit canary");
        }
        [Test, Explicit("Opt-in benchmark canary")]
        public void Benchmark() { Assert.Ignore("Benchmark needs an external opt-in"); }
    }
    [TestFixture, Explicit("Fixture descendants require a separate process")]
    public class Inherited {
        [Test] public void Child() {
            File.AppendAllText("explicit-canary-ran.txt", "inherited");
            Assert.Fail("Shared selector executed inherited Explicit canary");
        }
    }
}