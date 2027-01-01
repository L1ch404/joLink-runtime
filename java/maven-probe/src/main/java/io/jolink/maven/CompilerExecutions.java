package io.jolink.maven;

import java.io.File;
import java.util.*;
import io.jolink.compiler.ErrorPronePatching;
import javax.tools.JavaCompiler;
import javax.tools.ToolProvider;
import org.apache.maven.execution.MavenSession;
import org.apache.maven.lifecycle.internal.LifecycleExecutionPlanCalculator;
import org.apache.maven.lifecycle.internal.LifecycleTask;
import org.apache.maven.plugin.BuildPluginManager;
import org.apache.maven.plugin.MojoExecution;
import org.apache.maven.plugin.MojoExecutionException;
import org.apache.maven.plugin.PluginParameterExpressionEvaluator;
import org.apache.maven.project.MavenProject;
import org.apache.maven.toolchain.Toolchain;
import org.apache.maven.toolchain.ToolchainManager;
import org.codehaus.plexus.util.xml.Xpp3Dom;

/** Select compiler inputs from Maven's lifecycle plan without running a compiler. */
final class CompilerExecutions {
    /** One configured Mojo, in lifecycle order. Its explicit roots replace, not
     * extend, the project's default roots for this execution only. */
    static final class Pass {
        final String id, executable, jdkSource, output, source, target, release;
        final Xpp3Dom configuration;
        final List<String> roots;
        final File generated;

        Pass(String id, Xpp3Dom configuration, List<String> roots, String output, File generated,
                String source, String target, String release, String executable, String jdkSource) {
            this.id = id;
            this.configuration = configuration;
            this.roots = roots;
            this.output = output;
            this.generated = generated;
            this.source = source;
            this.target = target;
            this.release = release;
            this.executable = executable;
            this.jdkSource = jdkSource;
        }
    }

    static final class Scope {
        final List<Pass> passes = new ArrayList<>();
        final List<String> ids = new ArrayList<>();
        final Set<String> processorPasses = new LinkedHashSet<>();
        final List<Xpp3Dom> configurations = new ArrayList<>();
        Xpp3Dom configuration = new Xpp3Dom("configuration");
        boolean ambiguous;
        File generatedSourceDirectory;
        String executable;
        String jdkSource;
        MojoExecution execution;
        String moduleName;
        boolean strictComparison;
        final Set<String> warningPolicies = new LinkedHashSet<>();
        private final Set<Set<String>> selections = new HashSet<>();
        boolean standardOutputs = true;
        int highestTarget;

        boolean nativeSourcePasses() {
            return ambiguous && standardOutputs && selections.size() == ids.size();
        }

        boolean patchesSources(boolean tests) {
            for (Xpp3Dom config : configurations) {
                if (ErrorPronePatching.inPlace(ExportBuildWorldMojo.compilerArguments(config))) return true;
                Xpp3Dom extra = tests ? config.getChild("testCompilerArgument") : null;
                if (extra != null && extra.getValue() != null
                        && ErrorPronePatching.inPlace(Arrays.asList(MavenPlexus.split(extra.getValue())))) return true;
            }
            return false;
        }

        void add(Pass pass, boolean strict) {
            if (ids.isEmpty()) {
                configuration = pass.configuration;
                generatedSourceDirectory = pass.generated;
                executable = pass.executable;
                jdkSource = pass.jdkSource;
                strictComparison = strict;
            } else if (!Objects.equals(executable, pass.executable)
                    || !Objects.equals(generatedSourceDirectory, pass.generated)
                    || !equivalent(configuration, pass.configuration, strictComparison || strict, warningPolicies)) ambiguous = true;
            ids.add(pass.id);
            configurations.add(pass.configuration);
            passes.add(pass);
        }
    }

    final Scope main = new Scope();
    final Scope test = new Scope();

    static CompilerExecutions resolve(MavenSession session, MavenProject project,
            LifecycleExecutionPlanCalculator plans, BuildPluginManager plugins,
            ConfigurationSnapshot snapshot) throws MojoExecutionException {
        CompilerExecutions result = new CompilerExecutions();
        MavenProject previous = session.getCurrentProject();
        try {
            session.setCurrentProject(project);
            boolean tests = Boolean.parseBoolean(project.getProperties().getProperty("jolink.probe.testSourcesRequired", "true"));
            List<Object> tasks = Collections.singletonList(new LifecycleTask(tests ? "test-compile" : "compile"));
            ToolchainManager toolchains = session.getContainer().lookup(ToolchainManager.class);
            List<MojoExecution> lifecycle = plans.calculateExecutionPlan(session, project, tasks, false).getMojoExecutions();
            boolean finalCompile = SourcePreparation.hasMainCompile(lifecycle);
            for (MojoExecution execution : lifecycle) {
                if ("org.apache.maven.plugins".equals(execution.getGroupId())
                        && "maven-toolchains-plugin".equals(execution.getArtifactId())
                        && ("toolchain".equals(execution.getGoal()) || "select-jdk-toolchain".equals(execution.getGoal()))) {
                    // The Probe calls a goal directly, so validate hasn't run. Let Maven
                    // select (including discovery), once across preflight and export.
                    snapshot.observeToolchains(session);
                    String key = "jolink.toolchain." + execution.getGoal() + ":" + execution.getExecutionId();
                    if (project.getContextValue(key) == null) {
                        plans.setupMojoExecution(session, project, execution);
                        plugins.executeMojo(session, execution);
                        project.setContextValue(key, true);
                    }
                }
                if (!"org.apache.maven.plugins".equals(execution.getGroupId())
                        || !"maven-compiler-plugin".equals(execution.getArtifactId())) continue;
                String goal = execution.getGoal();
                if (!"compile".equals(goal) && !(tests && "testCompile".equals(goal))) continue;
                // The native plan excludes phase=none and inactive executions.
                // Maven also owns plugin/execution configuration inheritance.
                Xpp3Dom selected = project.getGoalConfiguration(execution.getGroupId(),
                        execution.getArtifactId(), execution.getExecutionId(), goal);
                selected = selected == null ? new Xpp3Dom("configuration") : new Xpp3Dom(selected);
                evaluate(selected, new PluginParameterExpressionEvaluator(session, execution));
                // Obtain the plugin's actual parameter defaults as well as user
                // overrides, without executing its compiler goal.
                plans.setupMojoExecution(session, project, execution);
                RequestedTests.configure(project, execution, selected);
                PluginParameterExpressionEvaluator evaluator = new PluginParameterExpressionEvaluator(session, execution);
                // A property alone need not appear in the effective POM's plugin XML.
                // Use the installed Mojo's binding, not a guessed property-name map:
                // old compiler versions do not bind every modern maven.compiler.* option.
                for (Xpp3Dom bound : execution.getConfiguration().getChildren()) {
                    if (selected.getChild(bound.getName()) != null || bound.getValue() == null
                            || !bound.getValue().startsWith("${maven.compiler.")) continue;
                    Object value = evaluator.evaluate(bound.getValue());
                    if (value instanceof String || value instanceof Number || value instanceof Boolean || value instanceof File) {
                        Xpp3Dom resolved = new Xpp3Dom(bound.getName());
                        resolved.setValue(value.toString());
                        selected.addChild(resolved);
                    }
                }
                String parameter = "compile".equals(goal) ? "generatedSourcesDirectory" : "generatedTestSourcesDirectory";
                if (finalCompile && "compile".equals(goal) && SourcePreparation.beforeMain(execution.getLifecyclePhase())) {
                    // This producer runs before the final roots even exist. Its filters
                    // are not the final compiler's. Keep it in the source-mutation check.
                    result.main.configurations.add(selected);
                    continue;
                }
                Xpp3Dom node = execution.getConfiguration().getChild(parameter);
                File generated = null;
                if (node != null) {
                    Object value = MojoParameters.value(node, evaluator);
                    if (value != null) generated = evaluator.alignToBaseDirectory(
                        value instanceof File ? (File) value : new File(value.toString())).getCanonicalFile();
                }
                Scope scope = "compile".equals(goal) ? result.main : result.test;
                // A later -proc:only consumes the first pass; it does not define a
                // second Java compiler model. Preserve its processor dependencies.
                if (!scope.ids.isEmpty() && ("only".equals(setting(execution, evaluator, "proc", ""))
                        || ExportBuildWorldMojo.compilerArguments(selected).contains("-proc:only"))) {
                    scope.processorPasses.add(execution.getExecutionId());
                    scope.configurations.add(selected);
                    continue;
                }
                String expected = "compile".equals(goal) ? project.getBuild().getOutputDirectory() : project.getBuild().getTestOutputDirectory();
                String actual = setting(execution, evaluator, "outputDirectory", "");
                scope.standardOutputs &= !actual.isEmpty() && new File(expected).getCanonicalFile()
                        .equals(evaluator.alignToBaseDirectory(new File(actual)).getCanonicalFile());
                String source = setting(execution, evaluator, "source", "");
                String target = setting(execution, evaluator, "target", "");
                String release = setting(execution, evaluator, "release", "");
                if (scope == result.test) {
                    source = setting(execution, evaluator, "testSource", source);
                    target = setting(execution, evaluator, "testTarget", target);
                    release = setting(execution, evaluator, "testRelease", release);
                }
                if (!release.isEmpty()) source = target = release;
                File output = actual.isEmpty() ? new File(expected) : evaluator.alignToBaseDirectory(new File(actual));
                if (!release.isEmpty() && Boolean.parseBoolean(setting(execution, evaluator, "multiReleaseOutput", "false")))
                    output = new File(output, "META-INF/versions/" + release);
                try {
                    scope.highestTarget = Math.max(scope.highestTarget,
                        Integer.parseInt(target.startsWith("1.") ? target.substring(2) : target));
                } catch (NumberFormatException unknownPlatform) {
                    scope.standardOutputs = false; // Don't guess the runtime required by a merged output.
                }
                Set<String> selection = new HashSet<>();
                List<String> roots = sourceRoots(execution, evaluator,
                        scope == result.main ? project.getCompileSourceRoots() : project.getTestCompileSourceRoots());
                for (String root : roots) selection.add("root:" + root);
                String[] filters = scope == result.main ? new String[]{"includes", "excludes"} : new String[]{"testIncludes", "testExcludes"};
                for (String filter : filters) {
                    Xpp3Dom patterns = selected.getChild(filter);
                    if (patterns != null) for (Xpp3Dom pattern : patterns.getChildren())
                        selection.add(filter + ":" + pattern.getValue());
                }
                scope.selections.add(selection);
                String explicit = setting(execution, evaluator, "executable", "").trim();
                String fork = setting(execution, evaluator, "fork", "false");
                String executable = explicit.isEmpty()
                        ? toolchainCompiler(session, toolchains, execution, evaluator, snapshot)
                        : Boolean.parseBoolean(fork) ? explicit : null;
                String jdkSource = executable != null && explicit.isEmpty() ? "maven_toolchain"
                        : Boolean.parseBoolean(fork) ? "maven_fork" : "build_jdk";
                // Option arity/validity below comes from the Maven JVM's javac.
                // A fork/toolchain can use a different JDK (even with compilerId=javac).
                scope.add(new Pass(execution.getExecutionId(), selected, roots, output.getCanonicalPath(),
                        generated, source, target, release, executable, jdkSource),
                        executable != null
                        || !"false".equalsIgnoreCase(fork)
                        || !"javac".equals(setting(execution, evaluator, "compilerId", "javac")));
                if (scope.execution == null) scope.execution = execution;
            }
            return result;
        } catch (Exception error) {
            throw new MojoExecutionException("Unable to resolve active Maven compiler executions", error);
        } finally {
            session.setCurrentProject(previous);
        }
    }

    static List<String> sourceRoots(MojoExecution execution, PluginParameterExpressionEvaluator evaluator,
            List<String> defaults) throws Exception {
        Xpp3Dom roots = execution.getConfiguration().getChild("compileSourceRoots");
        if (roots == null || roots.getChildCount() == 0 && roots.getValue() == null)
            return new ArrayList<>(defaults);
        List<Object> values = new ArrayList<>();
        if (roots.getChildCount() > 0) {
            for (Xpp3Dom entry : roots.getChildren()) values.add(MojoParameters.value(entry, evaluator));
        } else {
            Object value = MojoParameters.value(roots, evaluator);
            if (value instanceof Collection) values.addAll((Collection<?>) value);
            else if (value != null) Collections.addAll(values, value.toString().split(","));
        }
        List<String> paths = new ArrayList<>();
        for (Object value : values) {
            if (value == null || value.toString().trim().isEmpty()) continue;
            paths.add(evaluator.alignToBaseDirectory(new File(value.toString().trim())).getCanonicalPath());
        }
        return paths;
    }

    // Same precedence as AbstractCompilerMojo: an explicit executable suppresses
    // toolchains, but is launched only in forked mode. A toolchain enables fork.
    private static String toolchainCompiler(MavenSession session, ToolchainManager manager,
            MojoExecution execution, PluginParameterExpressionEvaluator evaluator,
            ConfigurationSnapshot snapshot) throws Exception {
        Xpp3Dom config = execution.getConfiguration().getChild("jdkToolchain");
        Toolchain selected = config == null ? null : requestedJdk(session, manager, config, evaluator, snapshot);
        if (selected == null) selected = manager.getToolchainFromBuildContext("jdk", session);
        return selected == null ? null : selected.findTool("javac");
    }

    // Both plugins use Maven's requirements map. Unlike javac, a test execution
    // with an explicit, unmatched toolchain must not silently use another JVM.
    static Toolchain requestedJdk(MavenSession session, ToolchainManager manager, Xpp3Dom config,
            PluginParameterExpressionEvaluator evaluator, ConfigurationSnapshot snapshot) throws Exception {
        snapshot.observeToolchains(session);
        Map<String,String> requirements = new LinkedHashMap<>();
        for (Xpp3Dom child : config.getChildren())
            requirements.put(child.getName(), Objects.toString(MojoParameters.value(child, evaluator), ""));
        List<Toolchain> matches = manager.getToolchains(session, "jdk", requirements);
        return matches.isEmpty() ? null : matches.get(0);
    }

    private static void evaluate(Xpp3Dom configuration, PluginParameterExpressionEvaluator evaluator)
            throws org.codehaus.plexus.component.configurator.expression.ExpressionEvaluationException {
        if (configuration.getValue() != null) {
            Object value = evaluator.evaluate(configuration.getValue());
            if (value instanceof String || value instanceof Number || value instanceof Boolean || value instanceof File)
                configuration.setValue(value.toString());
        }
        for (Xpp3Dom child : configuration.getChildren()) evaluate(child, evaluator);
    }

    private static String setting(MojoExecution execution, PluginParameterExpressionEvaluator evaluator,
                                  String name, String fallback) throws Exception {
        Xpp3Dom node = execution.getConfiguration().getChild(name);
        if (node == null) return fallback;
        Object value = MojoParameters.value(node, evaluator);
        return value == null ? fallback : value.toString();
    }

    /** Compare only; keep the original effective configuration for compilation and later validation. */
    private static boolean equivalent(Xpp3Dom left, Xpp3Dom right, boolean strict, Set<String> policies) {
        if (canonical(left).toString().equals(canonical(right).toString())) return true;
        if (strict) return false;
        JavaCompiler javac = ToolProvider.getSystemJavaCompiler();
        if (javac == null) return false;
        String first = optionalWarningKey(left, javac, policies);
        return first != null && first.equals(optionalWarningKey(right, javac, policies));
    }

    private static String optionalWarningKey(Xpp3Dom source, JavaCompiler javac, Set<String> policies) {
        // Do not guess how a free-form string, old argument map or argfile was tokenized.
        for (String key : Arrays.asList("compilerArgument", "compilerArguments", "testCompilerArgument",
                                       "testCompilerArguments", "testCompilerArgs"))
            if (source.getChild(key) != null) return null;
        Xpp3Dom copy = new Xpp3Dom(source);
        for (int i = copy.getChildCount() - 1; i >= 0; i--) {
            Xpp3Dom field = copy.getChild(i);
            if ("compilerArgs".equals(field.getName())) {
                if (field.getAttributeNames().length != 0 || field.getValue() != null) return null;
                for (Xpp3Dom arg : field.getChildren())
                    if (arg.getValue() != null && arg.getValue().startsWith("@")) return null;
                for (int j = 0; j < field.getChildCount();) {
                    Xpp3Dom arg = field.getChild(j);
                    String v = arg.getValue();
                    if (v == null || arg.getChildCount() != 0 || arg.getAttributeNames().length != 0
                            || (!"arg".equals(arg.getName()) && !"compilerArg".equals(arg.getName()))
                            || v.startsWith("-Xplugin:")) return null;
                    int operands = javac.isSupportedOption(v);
                    if (operands < 0 || j + operands >= field.getChildCount()) return null;
                    if (operands == 0 && ("-nowarn".equals(v) || "-deprecation".equals(v)
                            || "-Xlint".equals(v) || v.startsWith("-Xlint:") || "-Werror".equals(v))) {
                        if ("-Werror".equals(v)) policies.add(v);
                        field.removeChild(j);
                    } else j += 1 + operands; // An operand that looks like a warning option is still an operand.
                }
                if (field.getChildCount() == 0 && field.getValue() == null) copy.removeChild(i);
            } else if (("showWarnings".equals(field.getName()) || "showDeprecation".equals(field.getName())
                    || "failOnWarning".equals(field.getName()))
                    && field.getAttributeNames().length == 0 && field.getChildCount() == 0 && ("true".equalsIgnoreCase(field.getValue())
                    || "false".equalsIgnoreCase(field.getValue()))) {
                if ("failOnWarning".equals(field.getName()) && Boolean.parseBoolean(field.getValue()))
                    policies.add(field.getName());
                copy.removeChild(i);
            }
        }
        return canonical(copy).toString();
    }

    private static Xpp3Dom canonical(Xpp3Dom source) {
        Xpp3Dom result = new Xpp3Dom(source.getName());
        result.setValue(source.getValue());
        String[] attributes = source.getAttributeNames();
        Arrays.sort(attributes);
        for (String attribute : attributes) result.setAttribute(attribute, source.getAttribute(attribute));
        Xpp3Dom[] children = source.getChildren();
        // Order among equal-name entries (compiler args, processor paths) is
        // meaningful; ordering distinct scalar field names is not.
        if (!"compilerArgs".equals(source.getName()))
            Arrays.sort(children, Comparator.comparing(Xpp3Dom::getName));
        for (Xpp3Dom child : children) result.addChild(canonical(child));
        return result;
    }
}
