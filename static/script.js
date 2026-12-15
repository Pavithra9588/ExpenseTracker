// Dark mode toggle
function toggleDark() {
    document.body.classList.toggle("dark-mode");
    
    // Save to localStorage
    if (document.body.classList.contains("dark-mode")) {
        localStorage.setItem("theme", "dark");
    } else {
        localStorage.setItem("theme", "light");
    }

    // Refresh chart colors if chart exists
    if(window.myChart) {
        window.myChart.options.plugins.legend.labels.color = document.body.classList.contains("dark-mode") ? '#f5f6fa' : '#2d3436';
        window.myChart.update();
    }
}

// Load theme on start
window.onload = function() {
    const theme = localStorage.getItem("theme");
    if (theme === "dark") {
        document.body.classList.add("dark-mode");
    }
}