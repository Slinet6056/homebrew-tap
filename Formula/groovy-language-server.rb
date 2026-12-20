class GroovyLanguageServer < Formula
  desc "Language server for Groovy"
  homepage "https://github.com/GroovyLanguageServer/groovy-language-server"
  url "https://github.com/GroovyLanguageServer/groovy-language-server/archive/347d098a928707223ce44b52cc45174a6327a5f3.tar.gz"
  version "2026.05.19.204155"
  sha256 "65b92676edf3e57df2afb6703bd40cbeada166fcea3bd4345605babb6e2036f4"
  license "Apache-2.0"
  head "https://github.com/GroovyLanguageServer/groovy-language-server.git", branch: "master"

  livecheck do
    skip "No upstream releases or tags"
  end

  depends_on "gradle" => :build
  depends_on "openjdk"

  def install
    ENV["JAVA_HOME"] = Language::Java.java_home
    system "gradle", "--no-daemon", "shadowJar"
    jar = Dir["build/libs/*-all.jar"].fetch(0)
    libexec.install jar => "groovy-language-server-all.jar"
    bin.write_jar_script libexec/"groovy-language-server-all.jar", "groovy-language-server"
  end

  test do
    input =
      "Content-Length: 152\r\n" \
      "\r\n" \
      "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"" \
      "processId\":88075,\"rootUri\":null,\"capabilities\":{},\"trace\":\"ver" \
      "bose\",\"workspaceFolders\":null}}\r\n"

    output = pipe_output(bin/"groovy-language-server", input, 0)
    assert_match(/^Content-Length: \d+/i, output)
  end
end
