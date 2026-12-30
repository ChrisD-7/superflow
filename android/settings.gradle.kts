pluginManagement {
  repositories {
    google {
      content {
        includeGroupByRegex("androidx.*")
        includeGroupByRegex("com\\.android.*")
        includeGroupByRegex("com\\.google.*")
      }
    }
    mavenCentral()
    gradlePluginPortal()
  }
}

dependencyResolutionManagement {
  repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
  repositories {
    google {
      content {
        includeGroupByRegex("androidx.*")
        includeGroupByRegex("com\\.android.*")
        includeGroupByRegex("com\\.google.*")
      }
    }
    mavenCentral()
    // sherpa-onnx is not on Maven Central. gradle/verification-metadata.xml pins its SHA-256.
    exclusiveContent {
      forRepository {
        ivy("https://github.com/k2-fsa/sherpa-onnx/releases/download") {
          patternLayout { artifact("v[revision]/[module]-[revision].[ext]") }
          metadataSources { artifact() }
        }
      }
      filter { includeGroup("com.k2fsa.sherpa.onnx") }
    }
  }
}

plugins {
  id("org.gradle.toolchains.foojay-resolver-convention") version "1.0.0"
}

rootProject.name = "SuperFlow"

include(":app")
