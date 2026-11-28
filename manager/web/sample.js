const result = document.getElementById("sample-result");
document.getElementById("sample-start").addEventListener("click", async () => {
  result.textContent = "";
  result.dataset.state = "running";
  delete result.dataset.first;
  try {
    const response = await fetch("api/" + result.dataset.key);
    if (!response.ok) throw new Error("サンプルがエラーを返しました");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      result.textContent += decoder.decode(chunk.value, { stream: true });
      if (result.textContent) result.dataset.first = "yes";
    }
    result.textContent += decoder.decode();
    result.dataset.state = "done";
  } catch (error) {
    result.textContent = error.message;
    result.dataset.state = "error";
  }
});
