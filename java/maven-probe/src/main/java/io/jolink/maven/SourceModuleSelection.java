package io.jolink.maven;

import io.jolink.compiler.JavaSourceLookup;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.apache.maven.model.Plugin;
import org.apache.maven.model.PluginExecution;
import org.apache.maven.plugin.MojoExecutionException;
import org.codehaus.plexus.util.xml.Xpp3Dom;
import org.apache.maven.project.MavenProject;

/** Locate a main class or selected tests in Maven's effective roots before resolving dependencies. */
final class SourceModuleSelection {
    static List<File> languageRoots(MavenProject project, boolean tests) {
        List<File> roots = new ArrayList<>();
        for (String language : Arrays.asList("kotlin", "scala", "groovy"))
            roots.add(new File(project.getBasedir(), (tests ? "src/test/" : "src/main/") + language));
        return roots;
    }

    // Before resolving dependencies only the effective POM is available.
    private static void addSourceDirs(MavenProject project, boolean tests, List<File> roots) {
        for (Plugin plugin : project.getBuildPlugins()) {
            for (PluginExecution execution : plugin.getExecutions()) {
                for (String goal : execution.getGoals()) {
                    if (tests ? !SourcePreparation.testCompilerGoal(goal) : !"compile".equals(goal)) continue;
                    Xpp3Dom config = project.getGoalConfiguration(plugin.getGroupId(), plugin.getArtifactId(),
                            execution.getId(), goal);
                    if (config == null) continue;
                    for (Xpp3Dom child : config.getChildren()) {
                        if (!child.getName().toLowerCase(java.util.Locale.ROOT).contains("sourcedir")) continue;
                        for (Xpp3Dom dir : child.getChildCount() > 0 ? child.getChildren() : new Xpp3Dom[]{child}) {
                            if (dir.getValue() == null) continue;
                            File path = new File(dir.getValue());
                            roots.add(path.isAbsolute() ? path : new File(project.getBasedir(), dir.getValue()));
                        }
                    }
                }
            }
        }
    }

    static MavenProject select(List<MavenProject> projects, MavenProject requested, File directory,
            String selectors, boolean tests, String sourceFiles, Path output) throws IOException, MojoExecutionException {
        if (requested != null && !"pom".equals(requested.getPackaging())) return requested;
        List<MavenProject> modules = new ArrayList<>();
        for (MavenProject project : projects)
            if (!"pom".equals(project.getPackaging())) modules.add(project);
        if (modules.size() == 1) return modules.get(0);

        JavaSourceLookup lookup = new JavaSourceLookup(selectors, true);
        List<MavenProject> matches = new ArrayList<>();
        for (boolean search : new boolean[]{false, true}) {
            for (MavenProject project : modules) {
                List<File> roots = new ArrayList<>();
                for (String root : tests ? project.getTestCompileSourceRoots() : project.getCompileSourceRoots()) {
                    File source = new File(root);
                    roots.add(source.isAbsolute() ? source : new File(project.getBasedir(), root));
                }
                roots.addAll(languageRoots(project, tests));
                addSourceDirs(project, tests, roots);
                if (lookup.matches(roots, search,
                        () -> project.getProperties().getProperty("project.build.sourceEncoding"))) matches.add(project);
            }
            if (!matches.isEmpty()) break;
        }
        if (matches.size() == 1) return matches.get(0);
        if (matches.isEmpty() && sourceFiles != null && !sourceFiles.isEmpty()) {
            for (MavenProject project : modules) {
                boolean all = true;
                for (String name : sourceFiles.split(",")) {
                    File file = new File(name);
                    if (!file.isAbsolute()) file = new File(directory, name);
                    all &= file.getCanonicalFile().toPath().startsWith(project.getBasedir().getCanonicalFile().toPath());
                }
                if (all) matches.add(project);
            }
            if (matches.size() == 1) return matches.get(0);
        }
        String code = tests ? "FAST_TEST_MODULE_AMBIGUOUS" : "AMBIGUOUS_BUILD_MODULE";
        StringBuilder error = new StringBuilder(code);
        for (MavenProject project : matches.isEmpty() ? modules : matches) {
            error.append('\n').append(project.getBasedir().getCanonicalPath());
        }
        Files.write(output.resolve("selection-error.txt"), error.toString().getBytes(StandardCharsets.UTF_8));
        throw new MojoExecutionException("Select one Maven module or specify its project_path.");
    }
}
