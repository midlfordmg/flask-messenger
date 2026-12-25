const socket = io({
    withCredentials: true,
});
let currentChatId = null;

document.getElementById("messageInput").addEventListener("keydown", event => {
    if (event.key === "Enter") {
        sendMessage();
    }
})

function showCreateGroup() {
    document.getElementById("groupModal").style.display = "block";
}
function closeGroupModal() {
    document.getElementById("groupModal").style.display = "none";
}

async function loadChats() {
    const res = await fetch("/chats", {
        credentials: "include",
    });

    const chats = await res.json();

    const container = document.getElementById("chatList");
    container.innerHTML = "";

    chats.forEach((chat) => {
        const div = document.createElement("div");
        div.className = "chatDiv";

        function timeAgo(timestamp) {
            if (!timestamp) {
                return "";
            }

            const now = Date.now();
            const diff = now - timestamp * 1000;

            const seconds = Math.floor(diff / 1000);
            const minutes = Math.floor(seconds / 60);
            const hours = Math.floor(minutes / 60);
            const days = Math.floor(hours / 24);

            if (seconds < 60) {
                return "Now";
            }
            if (minutes < 60) {
                return `${minutes} min`;
            }
            if (hours < 24) {
                return `${hours} h`;
            }

            return `${days} d`;

        }

        div.innerHTML = `
            <img class="chatAvatar" src="${chat.avatar}">
            <div class="chatContent">
                <span class="chatListChatTitle">${chat.name}</span>
                <div class="lastMessageRow">
                    <small class="lastMessage">
                    <span class="messageSender">${chat.sender || ""}:</span> 
                    ${chat.last_message || ""}</small>
                    <small class="lastMessageTime">${timeAgo(chat.timestamp)}</small>
                </div>
            </div>
                `

        div.onclick = () => openChat(chat.chat_id);
        container.appendChild(div);
    });
}

async function openChat(chatId) {
    currentChatId = chatId;

    document.getElementById("messages").innerHTML = "<div class='loading'>Loading...</div>";
    document.getElementById("chatTitle").innerHTML = "<div class='loading'>Loading...</div>";
    document.getElementById("chatInfo").innerHTML = "<div class='loading'>Loading...</div>";

    socket.emit("join", { chat_id: chatId });

    document.getElementById("chatScreen").style.display = "none";
    document.getElementById("messagesScreen").style.display = "block";

    await Promise.all([
        loadChatInfo(),
        loadMessages()
    ]);
}

function backToChats() {
    currentChatId = null;

    document.getElementById("messagesScreen").style.display = "none";

    document.getElementById("chatScreen").style.display = "flex";
}

async function sendMessage() {
    const text = document.getElementById("messageInput").value;
    const chat_id = currentChatId;
    if( !text.trim() ){
        return;
    }

    document.getElementById("messageInput").value = "";

    await fetch("/send", {
        method: "POST",
        headers: {"Content-Type":"application/json"},
        credentials: "include",
        body: JSON.stringify({ chat_id, text })
    });
}

async function loadMessages() {
    console.log("loadMessages called");
    console.log("chat id" + currentChatId);

    const res = await fetch(`/messages?chat_id=${currentChatId}`, {
        credentials: "include",
    });

    const data = await res.json();

    console.log(data);

    const container = document.getElementById("messages");
    container.innerHTML = "";

    data.forEach(msg => {
        const div = document.createElement("div");
        if (msg.type === "message") {
            div.className = "messageDiv";
            div.innerHTML = `
                <img src="${msg.avatar}" class=msgUserAvatar>
                <div class="msgContentDiv">
                    <div class="msgTopDiv">
                        <span class="msgSenderName">${msg.sender}</span>
                        <span class="msgTime">${msg.timestamp}</span>
                    </div>
                <span class="msgContent">${msg.text}</span>
                </div>
`
            }
        else {
            div.className = "systemMessageDiv";
            div.innerHTML = `
            <span class="chatSysMsg">${msg.text}</span>`
        }
        container.appendChild(div);
    });

    container.scrollTop = container.scrollHeight;
}

async function searchUser() {
    const q = document.getElementById("searchHolder").value;

    const res = await fetch("/search_user?q=" + encodeURIComponent(q), {
        credentials: "include",
    });

    const users = await res.json();

    const container = document.getElementById("searchResults");
    container.innerHTML = "";

    users.forEach((u) => {
        const div = document.createElement("div");
        div.textContent = u.username + " (id : " + u.id + ")";

        div.style.cursor = "pointer";
        div.style.padding = "5px";

        div.onclick = () => openProfile(u.id);

        container.appendChild(div);
    })
}

async function createChat(userId) {
    const res = await fetch("/create_private_chat", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        credentials: "include",
        body: JSON.stringify({ user_id: userId }),
    });

    const data = await res.json();

    openChat(data.chat_id);
    loadChats();
}

async function createGroup() {
    const title = document.getElementById("groupTitle").value;

    if(!title.trim()) return;

    const res = await fetch("/create_group", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        credentials: "include",
        body: JSON.stringify({
            title,
            members: []
        }),
    });

    const data = await res.json();

    closeGroupModal();
    loadChats();
    openChat(data.chat_id);
}

async function logout() {
    await fetch("/logout", {
        method: "POST",
        credentials: "include"
    });
    location.href = "/login_page";
}

async function loadChatInfo() {
    const res = await fetch("/chat_info/" + currentChatId, {
        credentials: "include",
    });
    const chat = await res.json();
    document.getElementById("chatTitle").innerHTML =
        `<span id="chatTitleText">${chat.title}</span>`
    document.getElementById("chatAvatar").setAttribute("src", chat.avatar)
    document.getElementById("chatInfo").innerHTML =
        chat.is_group
            ? `<span id="chatInfoText"> ${chat.members} members </span>`
            : `<span id="chatInfoText">placeholder</span>`;
}

async function openChatInfo() {
    document.getElementById("chat").style.display = "none";
    document.getElementById("chatInfoScreen").style.display = "block";

    const container = document.getElementById("chatHeader");
    const div = document.createElement("div")

}

async function backToMsgScreen() {
    document.getElementById("chatInfoScreen").style.display = "none";
    document.getElementById("chat").style.display = "block";
}

async function addMember() {
    const username = prompt("Enter username");
    if (!username) return;

    const res = await fetch("/add_member", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        credentials: "include",
        body: JSON.stringify({
            chat_id: currentChatId,
            username: username,
        })
    });

    const data = await res.json();

    if (!res.ok) {
        alert(data.error);
        return;
    }
    loadChatInfo();

}

function openProfile(username) {
    window.location.href = "/profile/" + username;
}

window.onload = async () => {
    loadChats()
};

socket.on("new_message", (msg) => {
    if (msg.chat_id !== currentChatId) return;

    const container = document.getElementById("messages");

    const isAtBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 30;

    const div = document.createElement("div");
    if (msg.type === "message") {
        div.className = "messageDiv";
        div.innerHTML = `
            <img src="${msg.avatar}" class=msgUserAvatar>
            <div class="msgContentDiv">
                <div class="msgTopDiv">
                    <span class="msgSenderName">${msg.sender}</span>
                    <span class="msgTime">${msg.timestamp}</span>
                </div>
            <span class="msgContent">${msg.text}</span>
            </div>
`
    }
    else {
        div.className = "systemMessageDiv";
        div.innerHTML = `
        <span class="chatSysMsg">${msg.text}</span>`
    }
    container.appendChild(div);
    if (isAtBottom) {
        container.scrollTop = container.scrollHeight;
    }
    loadChats();
})

socket.on("chat_updated", () => {
    loadChats();
});

socket.on("chat_info_updated", (data) => {
    if (data.chat_id === currentChatId) {
        loadChatInfo();
    }
});