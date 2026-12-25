/* T-210 / FR-017 选品调研 Web 前端脚本。
 *
 * 规则：
 * - 只用原生 DOM API，不引入框架或构建链；
 * - 所有来自服务端的文本都用 textContent 写入，绝不拼接 HTML，
 *   不可信内容不会被当作 HTML 或脚本执行；
 * - 阶段状态直接采用服务端下发的 Pipeline 事件，页面不重算是否跳过；
 * - 写请求携带会话防伪令牌，场景只提交服务端声明的标识。
 */
(function () {
  "use strict";

  var meta = document.querySelector('meta[name="csrf-token"]');
  var csrfToken = meta ? meta.getAttribute("content") : "";
  var composer = document.getElementById("composer");
  var keywordInput = document.getElementById("keyword");
  var sendButton = document.getElementById("send");
  var scenarioSelect = document.getElementById("scenario");
  var chat = document.getElementById("chat");
  var report = document.getElementById("report");
  var errorBox = document.getElementById("error");
  var noticeBox = document.getElementById("notice");
  var stageList = document.getElementById("stages");

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  function clearError() {
    errorBox.textContent = "";
    errorBox.hidden = true;
  }

  function showNotice(message) {
    if (!message) {
      noticeBox.textContent = "";
      noticeBox.hidden = true;
      return;
    }
    noticeBox.textContent = message;
    noticeBox.hidden = false;
  }

  function stageRow(stageKey) {
    return stageList.querySelector('[data-stage="' + stageKey + '"]');
  }

  function setStageStatus(stageKey, status, note) {
    var row = stageRow(stageKey);
    if (!row) {
      return;
    }
    row.setAttribute("data-status", status);
    var statusCell = row.querySelector('[data-role="status"]');
    if (statusCell) {
      statusCell.textContent = status;
    }
    var noteCell = row.querySelector('[data-role="note"]');
    if (noteCell) {
      noteCell.textContent = note || "";
    }
  }

  function resetStages() {
    var rows = stageList.querySelectorAll(".stage");
    for (var index = 0; index < rows.length; index += 1) {
      rows[index].removeAttribute("data-status");
      var statusCell = rows[index].querySelector('[data-role="status"]');
      if (statusCell) {
        statusCell.textContent = "未开始";
      }
      var noteCell = rows[index].querySelector('[data-role="note"]');
      if (noteCell) {
        noteCell.textContent = "";
      }
    }
  }

  function appendMessage(role, text) {
    var empty = chat.querySelector(".chat-empty");
    if (empty) {
      empty.remove();
    }
    var wrapper = document.createElement("div");
    wrapper.className = "message " + role;
    wrapper.setAttribute("data-role", role);

    var roleLabel = document.createElement("span");
    roleLabel.className = "message-role";
    roleLabel.textContent = role === "user" ? "我" : "调研";
    wrapper.appendChild(roleLabel);

    var body = document.createElement("pre");
    body.className = "message-text";
    body.textContent = text;
    wrapper.appendChild(body);

    chat.appendChild(wrapper);
    chat.scrollTop = chat.scrollHeight;
  }

  function handleFrame(eventName, payload) {
    if (eventName === "stage") {
      setStageStatus(payload.stage_key, payload.status, payload.note);
      return;
    }
    if (eventName === "done") {
      report.textContent = payload.text || "";
      showNotice(payload.degradation_reason ? "降级说明：" + payload.degradation_reason : "");
      appendMessage("assistant", payload.text || "");
      return;
    }
    if (eventName === "error") {
      showError(payload.message || "调研执行失败，请稍后重试或转人工处理。");
    }
  }

  function parseFrames(buffer, onFrame) {
    var separator = buffer.indexOf("\n\n");
    while (separator >= 0) {
      var raw = buffer.slice(0, separator);
      buffer = buffer.slice(separator + 2);
      var eventName = "message";
      var dataLines = [];
      var lines = raw.split("\n");
      for (var index = 0; index < lines.length; index += 1) {
        var line = lines[index];
        if (line.indexOf("event:") === 0) {
          eventName = line.slice(6).trim();
        } else if (line.indexOf("data:") === 0) {
          dataLines.push(line.slice(5).replace(/^ /, ""));
        }
      }
      if (dataLines.length > 0) {
        var payload = {};
        try {
          payload = JSON.parse(dataLines.join("\n"));
        } catch (error) {
          payload = {};
        }
        onFrame(eventName, payload);
      }
      separator = buffer.indexOf("\n\n");
    }
    return buffer;
  }

  function readStream(response, onFrame) {
    var reader = response.body.getReader();
    var decoder = new TextDecoder("utf-8");
    var buffer = "";
    function step() {
      return reader.read().then(function (result) {
        if (result.done) {
          return;
        }
        buffer = buffer + decoder.decode(result.value, { stream: true });
        buffer = parseFrames(buffer, onFrame);
        return step();
      });
    }
    return step();
  }

  function submitResearch(text) {
    clearError();
    resetStages();
    appendMessage("user", text);
    sendButton.disabled = true;

    var payload = {
      keyword: text,
      scenario: scenarioSelect ? scenarioSelect.value : "default"
    };

    fetch("/research", {
      method: "POST",
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "X-CSRF-Token": csrfToken
      },
      body: JSON.stringify(payload)
    })
      .then(function (response) {
        if (!response.ok) {
          return response.json().then(function (body) {
            var message =
              body && body.error && body.error.message
                ? body.error.message
                : "请求被拒绝，请稍后重试。";
            throw new Error(message);
          });
        }
        return readStream(response, handleFrame);
      })
      .catch(function (error) {
        showError(error && error.message ? error.message : "调研执行失败，请稍后重试。");
      })
      .then(function () {
        sendButton.disabled = false;
      });
  }

  composer.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = keywordInput.value.trim();
    if (!text) {
      showError("请输入品类关键词。");
      return;
    }
    keywordInput.value = "";
    submitResearch(text);
  });
})();
