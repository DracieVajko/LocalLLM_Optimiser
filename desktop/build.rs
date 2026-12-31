//! Gives the Windows program its icon, name and version.

fn main() {
    println!("cargo:rerun-if-changed=../assets/llmoptimiser.ico");
    println!("cargo:rerun-if-changed=build.rs");
    #[cfg(windows)]
    {
        let mut resource = winresource::WindowsResource::new();
        resource
            .set_icon("../assets/llmoptimiser.ico")
            .set("ProductName", "LLMOptimiser")
            .set("FileDescription", "LLMOptimiser")
            .set("CompanyName", "LLMOptimiser project")
            .set("LegalCopyright", "MIT License")
            .set("OriginalFilename", "LLMOptimiser.exe");
        if let Err(error) = resource.compile() {
            // The program works without it, e.g. with a toolchain without rc.exe.
            println!("cargo:warning=the program has no icon: {error}");
        }
    }
}
