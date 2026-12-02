# Contributing to LAMB

🚀 **Welcome, Contributors!** 🚀

Thank you for your interest in contributing to LAMB (Learning Assistants Manager and Builder). This document guides you through the contribution process to help make LAMB even better for educators worldwide.

## 📌 About LAMB

LAMB is an open-source platform that enables educators to create AI-based learning assistants integrated with Learning Management Systems. Before contributing, please familiarize yourself with the project by reading the [README](README.md).

## 🧭 Ways to Contribute

We welcome contributions in many forms:

- 📝 **Documentation improvements** - Help improve guides, tutorials, and API documentation
- 🌍 **Translations** - Add support for new languages in the interface
- 🔌 **New LMS integrations** - Extend LTI support for additional platforms
- 🤖 **Model support** - Add integrations for new LLM providers
- 🐛 **Bug fixes** - Help identify and fix issues
- ✨ **New features** - Propose and implement new functionality

## 🚨 Reporting Issues

Found a bug or have a feature request? Please:

1. Check the [Issues tab](https://github.com/Lamb-Project/lamb/issues) to see if it's already reported
2. If not, open a new issue with a clear description
3. Include steps to reproduce (for bugs)
4. Provide relevant environment details (Docker version, browser, etc.)

## 💡 Pull Requests

Ready to contribute code? Here's how:

1. **Fork the repository** and create your branch from `main`
2. **Make your changes** following the project's coding style
3. **Test your changes** thoroughly
4. **Update documentation** if needed
5. **Submit a pull request** with a clear description of changes

### Development Setup

See the [Local Docker Deployment Guide](Documentation/installation/deployLocal.md) — in particular the *Development Overlay (Hot Reload)* section — for setting up your development environment.

### Code Style

- **Backend (Python)**: Follow PEP 8 guidelines
- **Unused imports and variables**: `bash scripts/lint-unused-python.sh` must pass (ruff F401/F841; CI runs it on every push)
- **Frontend (Svelte)**: Use JavaScript with JSDoc comments (not TypeScript)
- **Documentation**: Use Markdown with clear, concise language

## 🌐 Translations

LAMB supports multiple languages (Basque, Catalan, Spanish, English). To add a new language:

1. Locate the translation files in `frontend/svelte-app/src/lib/i18n/`
2. Create a new locale file based on the English template
3. Translate all strings while preserving the JSON structure
4. Submit a pull request with your translation

## 📚 Documentation

Help improve our documentation:

- Developer guides are in the `/Documentation` directory
- User documentation is available at [lamb-project.org](http://www.lamb-project.org)

## 🤔 Questions & Support

- **GitHub Issues**: For bugs and feature requests
- **GitHub Discussions**: For questions and community discussions
- **Website**: [lamb-project.org](http://www.lamb-project.org)

## 📜 License

By contributing to LAMB, you agree that your contributions will be licensed under the [GNU General Public License v3.0](LICENSE).

## 🙏 Thank You!

Your contributions help make LAMB a better tool for educators worldwide. We're excited to work with you!

---

**LAMB** - Empowering educators to create intelligent, privacy-respecting AI assistants for enhanced learning experiences.
