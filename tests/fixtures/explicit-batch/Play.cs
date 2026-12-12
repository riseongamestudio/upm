using NUnit.Framework;
namespace ExplicitBatchFixture {
    public class Player {
        [Test] public void Normal() { Assert.Pass(); }
        [Test, Explicit("PlayMode isolated canary")]
        public void Isolated() {
            System.IO.File.AppendAllText("explicit-canary-ran.txt", "playmode");
            Assert.Fail("Shared selector executed Explicit PlayMode canary");
        }
    }
}