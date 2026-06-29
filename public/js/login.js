document.getElementById("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const email = document.getElementById("email").value.trim();
  const password = document.getElementById("password").value;
  const errorMsg = document.getElementById("error-msg");

  try {
    await loginUser(email, password);
    window.location.href = "/index.html";
  } catch (err) {
    errorMsg.textContent = err.message;
    errorMsg.hidden = false;
  }
});
